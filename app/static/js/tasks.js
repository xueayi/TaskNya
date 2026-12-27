(function (global) {
    'use strict';

    var U = global.TaskNyaUtils;
    var F = global.TaskNyaForm;
    var escapeHtml = U.escapeHtml;
    var escapeAttr = U.escapeAttr;
    var icon = U.icon;

    var POLL_INTERVAL = 4000;
    var AUTOSAVE_DELAY = 900;
    var PREVIEW_DELAY = 650;
    var STORAGE_SELECTED = 'tasknya.tasks.selected';
    var STORAGE_THEME = 'tasknya-theme';
    var STORAGE_PENDING_NAMES = 'tasknya.tasks.draftNames';
    var MOBILE_BREAKPOINT = 960;
    var MOBILE_HISTORY_KEY = 'tasknyaTasksView';

    var MODE_LABELS = {
        single: '单一条件',
        or: '任一满足',
        and: '全部满足'
    };

    var state = {
        tasks: [],
        selectedId: null,
        tab: 'config',
        dirty: false,
        savingDraft: false,
        draftTimer: null,
        draftPromise: null,
        draftError: null,
        lastDraftSavedAt: null,
        editRevision: 0,
        loadedVersion: null,
        loadedAppliedConfig: null,
        loadedAppliedName: '',
        loadedTaskName: '',
        baseName: '',
        loadedSource: null,
        baseConfig: null,
        currentConfig: null,
        formLoadedTaskId: null,
        hasDraftDiff: false,
        openCards: {},
        validationIssues: [],
        showValidation: false,
        applying: false,
        actionBusy: {},
        serverChangedWhileEditing: false,
        conflictMessage: '',
        search: '',
        loading: true,
        loadError: null,
        detailRendered: false,
        polling: false,
        pollSeq: 0,
        syncError: null,
        lastSyncAt: null,
        history: [],
        historyLoading: false,
        historyError: null,
        historyTaskId: null,
        historyLoaded: false,
        historySeq: 0,
        preview: {
            loading: false,
            content: '',
            error: '',
            style: 'text',
            raw: false,
            seq: 0,
            forTaskId: null
        },
        testNotify: {
            busy: false,
            confirming: false,
            channel: null,
            taskId: null
        },
        previewTimer: null,
        sidebarSignature: '',
        pollTimer: null,
        mobileView: 'list',
        mobileHistoryPushed: false,
        listScroll: { top: 0, left: 0 }
    };

    function byId(id) {
        return document.getElementById(id);
    }

    function safeStorageGet(key) {
        try {
            return global.localStorage ? global.localStorage.getItem(key) : null;
        } catch (error) {
            return null;
        }
    }

    function safeStorageSet(key, value) {
        try {
            if (global.localStorage) global.localStorage.setItem(key, value);
        } catch (error) {
            // Ignore storage errors.
        }
    }

    function readPendingNames() {
        var raw = safeStorageGet(STORAGE_PENDING_NAMES);
        if (!raw) return {};
        try {
            var parsed = JSON.parse(raw);
            return U.isPlainObject(parsed) ? parsed : {};
        } catch (error) {
            return {};
        }
    }

    function writePendingNames(map) {
        safeStorageSet(STORAGE_PENDING_NAMES, JSON.stringify(map || {}));
    }

    function pendingDraftName(task) {
        var key = taskKey(task);
        if (!key) return '';
        var entry = readPendingNames()[key];
        if (!U.isPlainObject(entry)) return '';
        var name = typeof entry.name === 'string' ? entry.name : '';
        var base = typeof entry.base === 'string' ? entry.base : '';
        if (!name || name === String(task.name || '')) return '';
        if (base !== String(task.name || '')) return '';
        var draft = task.draft;
        if (U.isPlainObject(draft) && U.isPlainObject(draft.config) &&
            !U.isPlainObject(draft.monitor) && draft.name !== undefined) {
            return '';
        }
        return name;
    }

    function setPendingDraftName(taskId, name, baseName) {
        var key = taskId === null || taskId === undefined ? '' : String(taskId);
        if (!key) return;
        var map = readPendingNames();
        if (!name || name === baseName) {
            delete map[key];
        } else {
            map[key] = { name: String(name), base: String(baseName || '') };
        }
        writePendingNames(map);
    }

    function clearPendingDraftName(taskId) {
        var key = taskId === null || taskId === undefined ? '' : String(taskId);
        if (!key) return;
        var map = readPendingNames();
        if (Object.prototype.hasOwnProperty.call(map, key)) {
            delete map[key];
            writePendingNames(map);
        }
    }

    function withPendingDraftName(task) {
        if (!task) return task;
        var pending = pendingDraftName(task);
        if (!pending) return task;
        var draft = task.draft;
        var draftConfig = task.config;
        if (U.isPlainObject(draft) && U.isPlainObject(draft.monitor)) {
            draftConfig = draft;
        } else if (U.isPlainObject(draft) && U.isPlainObject(draft.config)) {
            draftConfig = draft.config;
        }
        var copy = Object.assign({}, task);
        copy.draft = { name: pending, config: U.deepClone(draftConfig) };
        return copy;
    }

    function displayTaskName(task) {
        if (!task) return '';
        var pending = pendingDraftName(task);
        if (pending) return pending;
        var draft = task.draft;
        if (U.isPlainObject(draft) && U.isPlainObject(draft.config) &&
            !U.isPlainObject(draft.monitor) && draft.name) {
            return String(draft.name);
        }
        return task.name ? String(task.name) : '';
    }

    function prunePendingNames(tasks) {
        var map = readPendingNames();
        var keys = Object.keys(map);
        if (!keys.length) return;
        var byId = {};
        (tasks || []).forEach(function (task) {
            var key = taskKey(task);
            if (key) byId[key] = task;
        });
        var changed = false;
        keys.forEach(function (key) {
            var entry = map[key];
            var task = byId[key];
            if (!task || !U.isPlainObject(entry) || String(task.name || '') !== String(entry.base || '')) {
                delete map[key];
                changed = true;
            }
        });
        if (changed) writePendingNames(map);
    }

    function taskKey(task) {
        return task && task.id !== undefined && task.id !== null ? String(task.id) : '';
    }

    function findTask(id) {
        if (id === null || id === undefined) return null;
        var key = String(id);
        for (var i = 0; i < state.tasks.length; i += 1) {
            if (taskKey(state.tasks[i]) === key) return state.tasks[i];
        }
        return null;
    }

    function selectedTask() {
        return findTask(state.selectedId);
    }

    function workspaceElement() {
        return document.querySelector('.workspace');
    }

    function isMobileLayout() {
        if (global.matchMedia) {
            return global.matchMedia('(max-width: ' + MOBILE_BREAKPOINT + 'px)').matches;
        }
        var width = global.innerWidth ||
            (document.documentElement && document.documentElement.clientWidth) || 0;
        return width > 0 && width <= MOBILE_BREAKPOINT;
    }

    function updateMobileViewUI() {
        var workspace = workspaceElement();
        if (!workspace) return;
        var sidebar = workspace.querySelector('.sidebar');
        var detail = byId('detailPane');
        if (!isMobileLayout()) {
            workspace.removeAttribute('data-mobile-view');
            if (sidebar) sidebar.removeAttribute('aria-hidden');
            if (detail) detail.removeAttribute('aria-hidden');
            return;
        }
        var view = state.mobileView === 'detail' ? 'detail' : 'list';
        workspace.setAttribute('data-mobile-view', view);
        if (sidebar) sidebar.setAttribute('aria-hidden', view === 'detail' ? 'true' : 'false');
        if (detail) detail.setAttribute('aria-hidden', view === 'list' ? 'true' : 'false');
    }

    function captureListScroll() {
        if (!isMobileLayout() || state.mobileView === 'detail') return;
        var list = byId('taskList');
        if (!list) return;
        state.listScroll = { top: list.scrollTop, left: list.scrollLeft };
    }

    function restoreListScroll(options) {
        var settings = options || {};
        var list = byId('taskList');
        if (!list) return;
        var position = state.listScroll || { top: 0, left: 0 };
        list.scrollTop = position.top;
        list.scrollLeft = position.left;
        if (!settings.ensureSelected || !state.selectedId) return;
        var items = list.querySelectorAll('.task-item');
        for (var i = 0; i < items.length; i += 1) {
            if (items[i].dataset.taskId === String(state.selectedId)) {
                if (typeof items[i].scrollIntoView === 'function') {
                    items[i].scrollIntoView({ block: 'nearest', inline: 'nearest' });
                }
                break;
            }
        }
    }

    function pushMobileHistoryEntry() {
        if (!global.history || typeof global.history.pushState !== 'function') return;
        try {
            var current = U.isPlainObject(global.history.state) ? global.history.state : {};
            if (current[MOBILE_HISTORY_KEY] === 'detail') {
                state.mobileHistoryPushed = true;
                return;
            }
            var next = Object.assign({}, current);
            next[MOBILE_HISTORY_KEY] = 'detail';
            global.history.pushState(next, '');
            state.mobileHistoryPushed = true;
        } catch (error) {
            state.mobileHistoryPushed = false;
        }
    }

    function normalizeMobileHistoryState() {
        if (!global.history || typeof global.history.replaceState !== 'function') return;
        try {
            var current = global.history.state;
            if (!U.isPlainObject(current) || !Object.prototype.hasOwnProperty.call(current, MOBILE_HISTORY_KEY)) {
                return;
            }
            var next = Object.assign({}, current);
            delete next[MOBILE_HISTORY_KEY];
            global.history.replaceState(Object.keys(next).length ? next : null, '');
        } catch (error) {
            // Ignore history errors.
        }
    }

    function showMobileDetail(options) {
        var settings = options || {};
        if (!isMobileLayout()) return;
        captureListScroll();
        var entering = state.mobileView !== 'detail';
        state.mobileView = 'detail';
        if (entering && !settings.fromHistory) pushMobileHistoryEntry();
        updateMobileViewUI();
        if (settings.resetScroll) {
            var scroll = byId('detailScroll');
            if (scroll) scroll.scrollTop = 0;
        }
        if (settings.focus) {
            var backBtn = byId('mobileBackBtn');
            if (backBtn && typeof backBtn.focus === 'function') {
                backBtn.focus({ preventScroll: true });
            }
        }
    }

    function showMobileList(options) {
        var settings = options || {};
        if (!isMobileLayout()) return;
        state.mobileView = 'list';
        updateMobileViewUI();
        restoreListScroll({ ensureSelected: !!settings.ensureSelected });
        if (settings.focus) {
            var list = byId('taskList');
            var target = list ? list.querySelector('.task-item.is-selected') : null;
            if (!target && list) target = list.querySelector('.task-item');
            if (!target) target = byId('taskSearch');
            if (target && typeof target.focus === 'function') {
                target.focus({ preventScroll: true });
            }
        }
    }

    function navigateBackToList() {
        if (!isMobileLayout()) return;
        var shouldGoBack = state.mobileHistoryPushed &&
            global.history && typeof global.history.back === 'function';
        state.mobileHistoryPushed = false;
        showMobileList({ focus: true, ensureSelected: true });
        if (shouldGoBack) {
            try {
                global.history.back();
            } catch (error) {
                // Ignore history errors.
            }
        }
    }

    function handlePopState(event) {
        if (!isMobileLayout()) return;
        var isDetail = !!(event && event.state && event.state[MOBILE_HISTORY_KEY] === 'detail');
        if (isDetail && state.selectedId) {
            state.mobileHistoryPushed = true;
            showMobileDetail({ fromHistory: true });
        } else {
            state.mobileHistoryPushed = false;
            showMobileList({ ensureSelected: true });
        }
    }

    function normalizeTask(task) {
        var raw = U.isPlainObject(task) ? task : {};
        var normalized = Object.assign({}, raw);
        normalized.id = raw.id;
        normalized.name = raw.name !== undefined && raw.name !== null ? String(raw.name) : '';
        normalized.status = raw.status || 'stopped';
        normalized.config = U.isPlainObject(raw.config) ? raw.config : null;
        normalized.draft = raw.draft !== undefined ? raw.draft : null;
        normalized.pending_count = raw.pending_count !== undefined ? raw.pending_count : null;
        normalized.scanned_count = raw.scanned_count !== undefined ? raw.scanned_count : null;
        normalized.last_success = raw.last_success !== undefined ? raw.last_success : null;
        normalized.error = raw.error || '';
        return normalized;
    }

    function extractTasks(data) {
        var list = Array.isArray(data) ? data : (data && Array.isArray(data.tasks) ? data.tasks : []);
        return list.filter(function (task) {
            return task && task.id !== undefined && task.id !== null;
        }).map(normalizeTask);
    }

    function taskHasDraft(task) {
        if (!task) return false;
        var draft = task.draft;
        if (!draft) return false;
        if (typeof draft === 'string') {
            return draft.trim() !== '' && draft.trim() !== 'null';
        }
        if (!U.isPlainObject(draft) || !Object.keys(draft).length) return false;
        if (U.isPlainObject(draft.config) && !U.isPlainObject(draft.monitor)) {
            var nameDiff = draft.name !== undefined && draft.name !== null && String(draft.name) !== String(task.name || '');
            return nameDiff || !U.configsEqual(draft.config, task.config);
        }
        return !U.configsEqual(draft, task.config);
    }

    function api(path, options) {
        var settings = options || {};
        var request = {
            method: settings.method || 'GET',
            headers: { 'Accept': 'application/json' }
        };
        if (settings.headers && U.isPlainObject(settings.headers)) {
            Object.keys(settings.headers).forEach(function (name) {
                request.headers[name] = settings.headers[name];
            });
        }
        if (settings.body !== undefined) {
            request.headers['Content-Type'] = 'application/json';
            request.body = JSON.stringify(settings.body);
        }
        if (settings.keepalive) request.keepalive = true;
        return fetch(path, request).then(function (response) {
            return response.text().then(function (rawText) {
                var data = null;
                if (rawText) {
                    try {
                        data = JSON.parse(rawText);
                    } catch (error) {
                        data = { message: rawText };
                    }
                }
                if (!response.ok) {
                    var message = (data && (data.message || data.error)) ||
                        ('请求失败（HTTP ' + response.status + '）');
                    var apiError = new Error(message);
                    apiError.status = response.status;
                    apiError.data = data || {};
                    throw apiError;
                }
                return data === null ? {} : data;
            });
        }, function () {
            var networkError = new Error('无法连接服务器，请检查服务是否正常运行');
            networkError.network = true;
            throw networkError;
        });
    }

    function extractMessage(response, fallback) {
        if (response && typeof response === 'object') {
            if (typeof response.message === 'string' && response.message) return response.message;
            if (typeof response.msg === 'string' && response.msg) return response.msg;
        }
        return fallback;
    }

    function isBusyStatus(status) {
        return ['initializing', 'running', 'rechecking', 'recovering', 'stopping'].indexOf(status) !== -1;
    }

    function canStart(status) {
        return ['initializing', 'running', 'rechecking', 'recovering', 'stopping'].indexOf(status) === -1;
    }

    function canStop(status) {
        return ['initializing', 'running', 'rechecking', 'recovering'].indexOf(status) !== -1;
    }

    function canTrigger(status) {
        return ['initializing', 'stopping'].indexOf(status) === -1;
    }

    function setInnerHtmlIfChanged(element, html) {
        if (!element) return false;
        if (element.innerHTML === html) return false;
        element.innerHTML = html;
        return true;
    }

    function currentFormName() {
        var input = byId('taskNameInput');
        return input ? input.value.trim() : '';
    }

    function getCurrentTheme() {
        return document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
    }

    function updateThemeToggle() {
        var button = byId('themeToggle');
        if (!button) return;
        var theme = getCurrentTheme();
        if (theme === 'dark') {
            button.innerHTML = icon('sun', 18);
            button.setAttribute('aria-label', '切换到浅色模式');
            button.title = '切换到浅色模式';
        } else {
            button.innerHTML = icon('moon', 18);
            button.setAttribute('aria-label', '切换到深色模式');
            button.title = '切换到深色模式';
        }
        var meta = document.querySelector('meta[name="theme-color"]');
        if (meta) meta.setAttribute('content', theme === 'dark' ? '#0b0c0f' : '#f3f4f7');
    }

    function applyTheme(theme, persist) {
        var next = theme === 'dark' ? 'dark' : 'light';
        document.documentElement.setAttribute('data-theme', next);
        if (persist) safeStorageSet(STORAGE_THEME, next);
        updateThemeToggle();
    }

    function toggleTheme() {
        applyTheme(getCurrentTheme() === 'dark' ? 'light' : 'dark', true);
    }

    function sidebarStatusDetail(task) {
        var status = task.status || 'stopped';
        if (status === 'error' && task.error) return '需要处理异常';
        if (status === 'running') return '正在按周期检测';
        if (status === 'initializing') return '正在建立初始状态';
        if (status === 'rechecking') return '文件稳定性检测中';
        if (status === 'recovering') return '正在恢复运行';
        if (status === 'stopping') return '正在安全停止';
        if (status === 'completed') return '已达到完成条件';
        return '等待启动';
    }

    function filteredTasks() {
        var keyword = state.search.trim().toLowerCase();
        if (!keyword) return state.tasks.slice();
        return state.tasks.filter(function (task) {
            var meta = U.statusMeta(task.status);
            var projectName = task.config && task.config.monitor ? String(task.config.monitor.project_name || '') : '';
            var haystack = [displayTaskName(task), task.name, projectName, task.status, meta.label, task.error || '']
                .join(' ').toLowerCase();
            return haystack.indexOf(keyword) !== -1;
        });
    }

    function updateTaskCount() {
        var el = byId('taskCount');
        if (!el) return;
        if (state.loading) {
            el.textContent = '加载中';
            return;
        }
        var total = state.tasks.length;
        var visible = filteredTasks().length;
        if (state.search.trim()) {
            el.textContent = visible + ' / ' + total + ' 个任务';
        } else {
            el.textContent = total + ' 个任务';
        }
    }

    function renderTaskItem(task) {
        var key = taskKey(task);
        var selected = key === state.selectedId;
        var status = task.status || 'stopped';
        var meta = U.statusMeta(status);
        var name = displayTaskName(task) ||
            (task.config && task.config.monitor && task.config.monitor.project_name) || '未命名任务';
        var hasDraft = taskHasDraft(withPendingDraftName(task));
        var metaParts = ['<span>' + escapeHtml(meta.label) + '</span>'];
        if (task.pending_count !== null && task.pending_count !== undefined) {
            metaParts.push('<span class="meta-sep">·</span><span>待稳定 ' + escapeHtml(U.formatNumber(task.pending_count)) + '</span>');
        }
        if (task.scanned_count !== null && task.scanned_count !== undefined) {
            metaParts.push('<span class="meta-sep">·</span><span>建档 ' + escapeHtml(U.formatNumber(task.scanned_count)) + '</span>');
        }
        var errorHtml = task.error
            ? '<span class="task-item-error" title="' + escapeAttr(task.error) + '">' + escapeHtml(task.error) + '</span>'
            : '';
        var titleAttr = name + (task.error ? '：' + task.error : '');
        return (
            '<button type="button" class="task-item' + (selected ? ' is-selected' : '') +
            '" data-action="select-task" data-task-id="' + escapeAttr(key) + '"' +
            (selected ? ' aria-current="true"' : '') + ' title="' + escapeAttr(titleAttr) + '">' +
            '<span class="status-dot tone-' + meta.tone + (meta.pulsing ? ' is-pulsing' : '') + '" aria-hidden="true"></span>' +
            '<span class="task-item-main">' +
            '<span class="task-item-title-row">' +
            '<span class="task-item-name">' + escapeHtml(name) + '</span>' +
            (hasDraft ? '<span class="draft-pill">草稿</span>' : '') +
            '</span>' +
            '<span class="task-item-meta">' + metaParts.join('') + '</span>' +
            errorHtml +
            '</span>' +
            '</button>'
        );
    }

    function renderTaskList(force) {
        var list = byId('taskList');
        if (!list) return;
        updateTaskCount();
        if (state.loading) {
            list.innerHTML =
                '<div class="sidebar-loading">' +
                '<div class="skeleton"></div><div class="skeleton"></div><div class="skeleton"></div>' +
                '</div>';
            state.sidebarSignature = '';
            return;
        }
        var tasks = filteredTasks();
        var signature = JSON.stringify({
            selected: state.selectedId,
            search: state.search,
            loadError: state.loadError,
            tasks: tasks.map(function (task) {
                return [taskKey(task), displayTaskName(task), task.name, task.status, task.pending_count,
                    task.scanned_count, task.error, taskHasDraft(withPendingDraftName(task))];
            })
        });
        if (!force && signature === state.sidebarSignature && list.children.length) return;
        state.sidebarSignature = signature;
        var listVisible = !isMobileLayout() || state.mobileView === 'list';
        var previousScroll = listVisible
            ? { top: list.scrollTop, left: list.scrollLeft }
            : state.listScroll;

        var activeItem = document.activeElement && document.activeElement.closest
            ? document.activeElement.closest('.task-item')
            : null;
        var focusId = activeItem && list.contains(activeItem) ? activeItem.dataset.taskId : null;

        if (state.loadError && !state.tasks.length) {
            list.innerHTML =
                '<div class="task-list-empty"><strong>任务加载失败</strong>' +
                '<p>' + escapeHtml(state.loadError) + '</p>' +
                '<button type="button" class="btn btn-secondary btn-sm" data-action="retry-load" style="margin-top:8px">重新加载</button></div>';
        } else if (!state.tasks.length) {
            list.innerHTML =
                '<div class="task-list-empty"><strong>还没有任务</strong>' +
                '<p>点击“新建任务”创建第一个监控任务。</p></div>';
        } else if (!tasks.length) {
            list.innerHTML =
                '<div class="task-list-empty"><strong>没有匹配的任务</strong>' +
                '<p>尝试其他关键词，或清除搜索条件。</p>' +
                '<button type="button" class="btn btn-secondary btn-sm" data-action="clear-search" style="margin-top:8px">清除搜索</button></div>';
        } else {
            list.innerHTML = tasks.map(renderTaskItem).join('');
        }

        if (listVisible) {
            list.scrollTop = previousScroll.top;
            list.scrollLeft = previousScroll.left;
            state.listScroll = { top: list.scrollTop, left: list.scrollLeft };
        }

        if (focusId) {
            var items = list.querySelectorAll('.task-item');
            for (var i = 0; i < items.length; i += 1) {
                if (items[i].dataset.taskId === focusId) {
                    items[i].focus();
                    break;
                }
            }
        }
    }

    function renderGlobalSummary() {
        var el = byId('globalSummary');
        if (!el) return;
        if (state.loading || !state.tasks.length) {
            el.hidden = true;
            el.innerHTML = '';
            return;
        }
        var running = 0;
        var errors = 0;
        var pending = 0;
        state.tasks.forEach(function (task) {
            if (isBusyStatus(task.status)) running += 1;
            if (task.status === 'error' || task.error) errors += 1;
            if (typeof task.pending_count === 'number') pending += task.pending_count;
        });
        var parts = ['<span class="summary-item"><strong>' + state.tasks.length + '</strong> 个任务</span>'];
        if (running > 0) {
            parts.push('<span class="summary-sep"></span><span class="summary-item tone-success">' +
                '<span class="status-dot"></span>运行中 <strong>' + running + '</strong></span>');
        }
        if (pending > 0) {
            parts.push('<span class="summary-sep"></span><span class="summary-item tone-warning">' +
                '待稳定 <strong>' + escapeHtml(U.formatNumber(pending)) + '</strong></span>');
        }
        if (errors > 0) {
            parts.push('<span class="summary-sep"></span><span class="summary-item tone-danger">' +
                '<span class="status-dot"></span>异常 <strong>' + errors + '</strong></span>');
        }
        el.innerHTML = parts.join('');
        el.hidden = false;
    }

    function updateSyncStatus(forceSyncing) {
        var wrap = byId('syncStatus');
        var textEl = byId('syncText');
        if (!wrap || !textEl) return;
        wrap.classList.remove('is-syncing', 'is-error');
        if (forceSyncing) {
            wrap.classList.add('is-syncing');
            textEl.textContent = '正在同步';
        } else if (state.syncError) {
            wrap.classList.add('is-error');
            textEl.textContent = '同步失败，稍后重试';
        } else if (state.lastSyncAt) {
            var date = new Date(state.lastSyncAt);
            var time = String(date.getHours()).padStart(2, '0') + ':' + String(date.getMinutes()).padStart(2, '0') + ':' +
                String(date.getSeconds()).padStart(2, '0');
            textEl.textContent = '已同步 ' + time;
        } else {
            textEl.textContent = '等待同步';
        }
    }

    function renderSidebar(forceList) {
        renderTaskList(forceList);
        renderGlobalSummary();
    }

    function resetFormState() {
        clearTimeout(state.draftTimer);
        state.draftTimer = null;
        state.dirty = false;
        state.savingDraft = false;
        state.draftPromise = null;
        state.draftError = null;
        state.lastDraftSavedAt = null;
        state.editRevision = 0;
        state.loadedVersion = null;
        state.loadedAppliedConfig = null;
        state.loadedAppliedName = '';
        state.loadedTaskName = '';
        state.baseName = '';
        state.loadedSource = null;
        state.baseConfig = null;
        state.currentConfig = null;
        state.formLoadedTaskId = null;
        state.hasDraftDiff = false;
        state.validationIssues = [];
        state.showValidation = false;
        state.serverChangedWhileEditing = false;
        state.conflictMessage = '';
        state.applying = false;
        state.actionBusy = {};
        state.openCards = {};
        state.detailRendered = false;
    }

    function isFormFocused() {
        var form = byId('taskForm');
        var active = document.activeElement;
        if (!form || !active || !form.contains(active)) return false;
        var tag = active.tagName;
        return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
    }

    function renderLoadingDetail() {
        var inner = byId('detailInner');
        var footer = byId('detailFooter');
        if (!inner) return;
        if (footer) footer.hidden = true;
        inner.innerHTML =
            '<div class="loading-detail">' +
            '<div class="card loading-hero">' +
            '<div class="skeleton skeleton-line" style="width:120px"></div>' +
            '<div class="skeleton skeleton-title"></div>' +
            '<div class="skeleton skeleton-line" style="width:56%"></div>' +
            '<div class="loading-stats"><div class="skeleton"></div><div class="skeleton"></div>' +
            '<div class="skeleton"></div><div class="skeleton"></div></div>' +
            '</div>' +
            '<div class="tabs"><div class="skeleton skeleton-line" style="width:250px;height:32px"></div></div>' +
            '<div class="card loading-card">' +
            '<div class="skeleton skeleton-line" style="width:34%"></div>' +
            '<div class="skeleton skeleton-line"></div>' +
            '<div class="skeleton skeleton-line"></div>' +
            '<div class="skeleton skeleton-line" style="width:46%"></div>' +
            '</div>' +
            '</div>';
    }

    function renderNoTaskDetail(kind, message) {
        var inner = byId('detailInner');
        var footer = byId('detailFooter');
        if (!inner) return;
        if (footer) footer.hidden = true;
        state.detailRendered = false;
        var body;
        if (kind === 'error') {
            body =
                '<div class="card error-detail-card">' +
                '<span class="empty-illustration">' + icon('alert', 32) + '</span>' +
                '<h2>无法加载任务</h2>' +
                '<p>' + escapeHtml(message || '服务暂时不可用，请稍后重试。') + '</p>' +
                '<button type="button" class="btn btn-primary" data-action="retry-load">' + icon('refresh', 15) + ' 重新加载</button>' +
                '</div>';
        } else if (kind === 'select') {
            body =
                '<div class="card empty-detail-card">' +
                '<span class="empty-illustration">' + icon('grid', 32) + '</span>' +
                '<h2>选择一个任务</h2>' +
                '<p>从左侧任务列表中选择任务，查看并编辑它的配置、通知渠道与历史日志。</p>' +
                '</div>';
        } else {
            body =
                '<div class="card empty-detail-card">' +
                '<span class="empty-illustration">' + icon('terminal', 32) + '</span>' +
                '<h2>创建你的第一个监控任务</h2>' +
                '<p>TaskNya 可以监控文件、日志、GPU 功耗、目录、WebDAV 与 HTTP 接口，完成时通过多个通知渠道提醒你。</p>' +
                '<button type="button" class="btn btn-primary btn-lg" data-action="new-task">' + icon('plus', 16) + ' 新建任务</button>' +
                '</div>';
        }
        inner.innerHTML = '<div class="empty-detail">' + body + '</div>';
    }

    function resetHistoryForTask(taskId) {
        state.history = [];
        state.historyLoading = false;
        state.historyError = null;
        state.historyTaskId = taskId || null;
        state.historyLoaded = false;
        state.historySeq += 1;
        updateHistoryCount();
    }

    function resetPreviewForTask() {
        clearTimeout(state.previewTimer);
        state.previewTimer = null;
        state.preview.loading = false;
        state.preview.content = '';
        state.preview.error = '';
        state.preview.raw = false;
        state.preview.forTaskId = null;
        state.preview.seq += 1;
    }

    function renderDetail(options) {
        var settings = options || {};
        var inner = byId('detailInner');
        var footer = byId('detailFooter');
        var scroll = byId('detailScroll');
        if (!inner || !footer) return;
        var previousScroll = scroll ? scroll.scrollTop : 0;
        var task = selectedTask();

        if (state.loading) {
            renderLoadingDetail();
            return;
        }
        if (!task) {
            resetFormState();
            if (state.loadError && !state.tasks.length) {
                renderNoTaskDetail('error', state.loadError);
            } else if (state.tasks.length) {
                renderNoTaskDetail('select');
            } else {
                renderNoTaskDetail('empty');
            }
            return;
        }

        var source = state.loadedSource && state.formLoadedTaskId === taskKey(task)
            ? state.loadedSource
            : F.getTaskSource(task);

        var tabsHtml =
            '<div class="tabs-row">' +
            '<div class="tabs" role="tablist" aria-label="任务详情">' +
            '<button type="button" class="tab" role="tab" id="tab-config" aria-controls="panel-config" ' +
            'aria-selected="false" tabindex="-1" data-action="switch-tab" data-tab="config">' +
            icon('sliders', 15) + ' 监控配置</button>' +
            '<button type="button" class="tab" role="tab" id="tab-notify" aria-controls="panel-notify" ' +
            'aria-selected="false" tabindex="-1" data-action="switch-tab" data-tab="notify">' +
            icon('bell', 15) + ' 通知与预览</button>' +
            '<button type="button" class="tab" role="tab" id="tab-history" aria-controls="panel-history" ' +
            'aria-selected="false" tabindex="-1" data-action="switch-tab" data-tab="history">' +
            icon('history', 15) + ' 历史日志 <span class="tab-count" id="historyCount" hidden></span></button>' +
            '</div>' +
            '</div>';

        inner.innerHTML =
            '<section class="card hero-card" id="heroCard" aria-label="任务概览">' +
            '<div class="hero-top">' +
            '<div class="hero-heading">' +
            '<div class="hero-eyebrow" id="heroEyebrow"></div>' +
            '<h1 class="hero-title" id="heroTitle"></h1>' +
            '<p class="hero-subtitle" id="heroSubtitle"></p>' +
            '</div>' +
            '<div class="hero-actions" id="heroActions"></div>' +
            '</div>' +
            '<div class="stats-grid" id="heroStats"></div>' +
            '<div class="hero-alerts" id="heroAlerts"></div>' +
            '</section>' +
            tabsHtml +
            '<form id="taskForm" class="task-form" novalidate autocomplete="off" aria-label="任务配置">' +
            '<div id="panel-config" class="tab-panel" role="tabpanel" aria-labelledby="tab-config"></div>' +
            '<div id="panel-notify" class="tab-panel" role="tabpanel" aria-labelledby="tab-notify" hidden></div>' +
            '</form>' +
            '<div id="panel-history" class="tab-panel" role="tabpanel" aria-labelledby="tab-history" hidden></div>';

        var configContainer = byId('panel-config');
        var notifyContainer = byId('panel-notify');
        F.setLastTaskName(source.name);
        F.renderConfig(configContainer, source.config, {
            taskName: source.name,
            openCards: state.openCards
        });
        F.renderNotifications(notifyContainer, source.config, {
            openCards: state.openCards
        });
        var form = byId('taskForm');
        if (form) F.syncUI(form);
        updateTestNotifyUI();

        footer.innerHTML =
            '<div class="detail-footer-inner">' +
            '<div class="footer-left">' +
            '<span class="save-state" id="saveState"><span class="save-dot"></span>' +
            '<span class="save-text" id="saveText">所有更改已应用</span></span>' +
            '<button type="button" class="link-btn" id="retryDraftBtn" data-action="retry-draft" hidden>重试保存</button>' +
            '</div>' +
            '<div class="footer-actions">' +
            '<button type="button" class="btn btn-secondary" id="reloadServerBtn" data-action="reload-server" hidden>' +
            icon('refresh', 15) + ' 载入最新</button>' +
            '<button type="button" class="btn btn-ghost" id="discardBtn" data-action="discard-draft">' +
            icon('restore', 15) + ' 还原</button>' +
            '<button type="button" class="btn btn-primary" id="applyBtn" data-action="apply-task">' +
            icon('check', 15) + ' 保存并应用 <span class="key-hint" aria-hidden="true">' +
            (isMacPlatform() ? '⌘S' : 'Ctrl S') + '</span></button>' +
            '</div>' +
            '</div>';
        footer.hidden = false;
        state.detailRendered = true;

        updateHero();
        updateHistoryCount();
        applyTabUI();
        updateSaveUI();
        if (state.tab === 'notify') {
            updatePreviewMetaUI();
            renderPreview();
            schedulePreview(40);
        } else if (state.tab === 'history') {
            if (state.historyTaskId !== taskKey(task) || !state.historyLoaded) {
                loadHistory(taskKey(task));
            } else {
                renderHistoryPanel();
            }
        }
        if (scroll) {
            scroll.scrollTop = settings.preserveScroll ? previousScroll : 0;
        }
    }

    function isMacPlatform() {
        var platform = (global.navigator && (navigator.platform || navigator.userAgent)) || '';
        return /Mac|iPhone|iPad|iPod/.test(platform);
    }

    function computeFormSummary() {
        var form = byId('taskForm');
        var task = selectedTask();
        if (!form) {
            var config = task && task.config ? task.config : null;
            var monitor = config && config.monitor ? config.monitor : {};
            var count = F.MONITOR_DEFS.filter(function (def) {
                return !!monitor[def.configKey];
            }).length;
            return {
                projectName: task && task.name ? task.name : '',
                activeCount: count,
                mode: monitor.condition_mode || 'single'
            };
        }
        var activeCount = 0;
        F.MONITOR_DEFS.forEach(function (def) {
            var input = form.querySelector('input[data-monitor="' + def.key + '"]');
            if (input && input.checked) activeCount += 1;
        });
        var modeInput = form.querySelector('input[data-config="monitor.condition_mode"]:checked');
        var projectInput = form.querySelector('[data-config="monitor.project_name"]');
        return {
            projectName: projectInput ? projectInput.value.trim() : '',
            activeCount: activeCount,
            mode: modeInput ? modeInput.value : 'single'
        };
    }

    function updateHero() {
        if (!selectedTask()) return;
        updateHeroHeader();
        updateHeroActions();
        updateHeroStats();
        updateHeroAlerts();
    }

    function updateHeroHeader() {
        var task = selectedTask();
        var eyebrow = byId('heroEyebrow');
        var title = byId('heroTitle');
        var subtitle = byId('heroSubtitle');
        if (!task || !eyebrow || !title || !subtitle) return;
        var status = task.status || 'stopped';
        var meta = U.statusMeta(status);
        var draftVisible = state.dirty || state.hasDraftDiff || (state.loadedSource && state.loadedSource.hasDraft);
        var eyebrowHtml =
            '<span class="status-pill tone-' + meta.tone + '">' +
            '<span class="status-dot' + (meta.pulsing ? ' is-pulsing' : '') + '"></span>' +
            escapeHtml(meta.label) + '</span>' +
            (draftVisible ? '<span class="draft-pill">草稿未应用</span>' : '');
        setInnerHtmlIfChanged(eyebrow, eyebrowHtml);
        var formName = currentFormName();
        var displayName = (state.dirty || state.hasDraftDiff) && formName ? formName : (task.name || formName || '未命名任务');
        if (title.textContent !== displayName) title.textContent = displayName;
        updateHeroSubtitle();
    }

    function updateHeroSubtitle() {
        var subtitle = byId('heroSubtitle');
        if (!subtitle) return;
        var summary = computeFormSummary();
        var parts = [];
        parts.push('项目 ' + (summary.projectName || '未命名'));
        if (summary.activeCount > 0) {
            parts.push('已启用 ' + summary.activeCount + ' 项监控');
            parts.push(MODE_LABELS[summary.mode] || '单一条件');
        } else {
            parts.push('尚未启用监控条件');
        }
        var text = parts.join(' · ');
        if (subtitle.textContent !== text) subtitle.textContent = text;
    }

    function updateHeroActions() {
        var task = selectedTask();
        var container = byId('heroActions');
        if (!task || !container) return;
        var status = task.status || 'stopped';
        var busy = state.actionBusy || {};
        var startDisabled = !canStart(status) || !!busy.start || state.applying;
        var stopDisabled = !canStop(status) || !!busy.stop || state.applying;
        var triggerDisabled = !canTrigger(status) || !!busy.trigger || state.applying;
        var startClass = canStart(status) ? 'btn btn-primary btn-sm' : 'btn btn-secondary btn-sm';
        var html =
            '<button type="button" class="' + startClass + (busy.start ? ' is-loading' : '') +
            '" data-action="start-task"' + (startDisabled ? ' disabled' : '') + ' title="启动任务">' +
            icon('play', 14) + ' 启动</button>' +
            '<button type="button" class="btn btn-secondary btn-sm' + (busy.stop ? ' is-loading' : '') +
            '" data-action="stop-task"' + (stopDisabled ? ' disabled' : '') + ' title="停止任务">' +
            icon('stop', 14) + ' 停止</button>' +
            '<button type="button" class="btn btn-secondary btn-sm' + (busy.trigger ? ' is-loading' : '') +
            '" data-action="trigger-task"' + (triggerDisabled ? ' disabled' : '') + ' title="立即执行一次检测">' +
            icon('bolt', 14) + ' 立即触发</button>' +
            '<button type="button" class="btn btn-ghost btn-sm delete-action" data-action="delete-task"' +
            (state.applying ? ' disabled' : '') + ' title="删除任务">' +
            icon('trash', 14) + ' 删除</button>';
        setInnerHtmlIfChanged(container, html);
    }

    function updateHeroStats() {
        var task = selectedTask();
        var container = byId('heroStats');
        if (!task || !container) return;
        var status = task.status || 'stopped';
        var meta = U.statusMeta(status);
        var pending = task.pending_count;
        var scanned = task.scanned_count;
        var pendingNumber = typeof pending === 'number' ? pending : Number(pending);
        var hasPending = pending !== null && pending !== undefined && isFinite(pendingNumber);
        var hasScanned = scanned !== null && scanned !== undefined && isFinite(Number(scanned));
        var lastSuccess = task.last_success;
        var lastValue = lastSuccess ? U.formatRelativeTime(lastSuccess) : '从未';
        var lastFull = lastSuccess ? U.formatDateTime(lastSuccess) : '';
        var html =
            '<div class="stat-tile">' +
            '<span class="stat-label">' + icon('shield', 13) + '当前状态</span>' +
            '<span class="stat-value is-text"><span class="status-pill tone-' + meta.tone + '">' +
            '<span class="status-dot' + (meta.pulsing ? ' is-pulsing' : '') + '"></span>' +
            escapeHtml(meta.label) + '</span></span>' +
            '<span class="stat-sub">' + escapeHtml(sidebarStatusDetail(task)) + '</span>' +
            '</div>' +
            '<div class="stat-tile">' +
            '<span class="stat-label">' + icon('eye', 13) + '待稳定</span>' +
            '<span class="stat-value' + (hasPending && pendingNumber > 0 ? ' is-warning' : '') + '">' +
            escapeHtml(hasPending ? U.formatNumber(pendingNumber) : '—') + '</span>' +
            '<span class="stat-sub">' + (hasPending && pendingNumber > 0 ? '等待文件稳定性检测' : '当前无待稳定变化') + '</span>' +
            '</div>' +
            '<div class="stat-tile">' +
            '<span class="stat-label">' + icon('folder', 13) + '建档条数</span>' +
            '<span class="stat-value">' + escapeHtml(hasScanned ? U.formatNumber(scanned) : '—') + '</span>' +
            '<span class="stat-sub">已扫描并建档的条目</span>' +
            '</div>' +
            '<div class="stat-tile">' +
            '<span class="stat-label">' + icon('checkCircle', 13) + '上次成功</span>' +
            '<span class="stat-value is-text"' + (lastFull ? ' title="' + escapeAttr(lastFull) + '"' : '') + '>' +
            escapeHtml(lastValue) + '</span>' +
            '<span class="stat-sub">' + escapeHtml(lastFull || '尚无成功触发记录') + '</span>' +
            '</div>';
        setInnerHtmlIfChanged(container, html);
    }

    function updateHeroAlerts() {
        var task = selectedTask();
        var container = byId('heroAlerts');
        if (!task || !container) return;
        var parts = [];
        if (task.error) {
            parts.push(
                '<div class="alert-banner danger tone-danger" role="alert">' +
                '<span class="alert-banner-icon">' + icon('alert', 17) + '</span>' +
                '<div class="alert-banner-body"><div class="alert-banner-title">任务异常</div>' +
                '<div class="alert-banner-text">' + escapeHtml(task.error) + '</div></div>' +
                '</div>'
            );
        }
        if (state.serverChangedWhileEditing) {
            parts.push(
                '<div class="alert-banner warning tone-warning" role="status">' +
                '<span class="alert-banner-icon">' + icon('info', 17) + '</span>' +
                '<div class="alert-banner-body"><div class="alert-banner-title">服务器配置已更新</div>' +
                '<div class="alert-banner-text">服务器上的配置已更新' +
                '，当前编辑尚未被覆盖。可先保存你的草稿，再选择载入最新配置。</div></div>' +
                '<button type="button" class="btn btn-secondary btn-sm alert-banner-action" data-action="reload-server">载入最新</button>' +
                '</div>'
            );
        }
        if (state.conflictMessage) {
            parts.push(
                '<div class="alert-banner danger tone-danger" role="alert">' +
                '<span class="alert-banner-icon">' + icon('alert', 17) + '</span>' +
                '<div class="alert-banner-body"><div class="alert-banner-title">应用失败</div>' +
                '<div class="alert-banner-text">' + escapeHtml(state.conflictMessage) + '</div></div>' +
                '<button type="button" class="btn btn-secondary btn-sm alert-banner-action" data-action="reload-server">载入最新</button>' +
                '</div>'
            );
        }
        setInnerHtmlIfChanged(container, parts.join(''));
    }

    function updateHistoryCount() {
        var countEl = byId('historyCount');
        if (!countEl) return;
        if (!state.selectedId || !state.historyTaskId || state.historyTaskId !== state.selectedId) {
            countEl.hidden = true;
            return;
        }
        countEl.hidden = false;
        countEl.textContent = state.historyLoaded ? String(state.history.length) : '…';
    }

    function applyTabUI() {
        var tabs = ['config', 'notify', 'history'];
        tabs.forEach(function (tab) {
            var button = byId('tab-' + tab);
            var panel = byId('panel-' + tab);
            var active = state.tab === tab;
            if (button) {
                button.setAttribute('aria-selected', active ? 'true' : 'false');
                button.tabIndex = active ? 0 : -1;
            }
            if (panel) panel.hidden = !active;
        });
    }

    function setTab(tab) {
        if (['config', 'notify', 'history'].indexOf(tab) === -1) return;
        state.tab = tab;
        applyTabUI();
        if (!state.selectedId) return;
        if (tab === 'notify') {
            updatePreviewMetaUI();
            renderPreview();
            schedulePreview(160);
        } else if (tab === 'history') {
            if (state.historyTaskId !== state.selectedId || !state.historyLoaded) {
                loadHistory(state.selectedId);
            } else {
                renderHistoryPanel();
                loadHistory(state.selectedId, { silent: true });
            }
        }
    }

    function loadFormFromTask(task, options) {
        var settings = options || {};
        if (!task) return;
        var effectiveTask = withPendingDraftName(task);
        var source = F.getTaskSource(effectiveTask);
        clearTimeout(state.draftTimer);
        state.draftTimer = null;
        state.selectedId = taskKey(task);
        state.loadedVersion = task.version !== undefined ? task.version : null;
        state.loadedAppliedConfig = task.config ? U.deepClone(task.config) : U.deepClone(source.config);
        state.loadedAppliedName = task.name || '';
        state.loadedTaskName = source.name;
        state.baseName = task.name || source.name;
        state.loadedSource = {
            name: source.name,
            config: U.deepClone(source.config),
            hasDraft: source.hasDraft
        };
        state.baseConfig = U.deepClone(source.config);
        state.currentConfig = U.deepClone(source.config);
        state.formLoadedTaskId = taskKey(task);
        state.hasDraftDiff = taskHasDraft(effectiveTask) ||
            (source.hasDraft && !U.configsEqual(source.config, state.loadedAppliedConfig));
        state.dirty = false;
        state.savingDraft = false;
        state.draftError = null;
        state.lastDraftSavedAt = null;
        state.editRevision = 0;
        state.showValidation = false;
        state.validationIssues = [];
        state.serverChangedWhileEditing = false;
        state.conflictMessage = '';
        state.applying = false;
        state.actionBusy = {};
        F.setLastTaskName(source.name);
        renderDetail({ preserveScroll: !!settings.preserveScroll });
    }

    async function selectTask(id, options) {
        var settings = options || {};
        var nextId = id === null || id === undefined ? '' : String(id);
        if (!nextId) return false;
        var nextTask = findTask(nextId);
        if (!nextTask) return false;
        if (nextId === state.selectedId && state.detailRendered && !settings.force) {
            if (settings.openDetail) {
                showMobileDetail({ resetScroll: true, focus: !!settings.fromUser });
            }
            return true;
        }
        if (state.selectedId && state.selectedId !== nextId && !settings.skipFlush) {
            var flushed = await flushDraftForCurrent({ silent: true });
            if (flushed === false) {
                U.toast('当前任务的草稿尚未保存，请先修正格式错误或重试保存后再切换', { type: 'error' });
                focusFirstInvalid();
                return false;
            }
        }
        if (state.selectedId !== nextId) {
            resetPreviewForTask();
        }
        state.selectedId = nextId;
        safeStorageSet(STORAGE_SELECTED, nextId);
        if (state.historyTaskId !== nextId) resetHistoryForTask(nextId);
        else updateHistoryCount();
        loadFormFromTask(nextTask, { preserveScroll: !!settings.preserveScroll });
        renderSidebar();
        if (state.tab === 'history') {
            loadHistory(nextId);
        }
        if (settings.openDetail) {
            showMobileDetail({ resetScroll: true, focus: !!settings.fromUser });
        }
        return true;
    }

    async function applyTasks(tasks, options) {
        var settings = options || {};
        state.tasks = tasks;
        prunePendingNames(tasks);
        state.loading = false;
        state.loadError = null;
        state.syncError = null;
        state.lastSyncAt = Date.now();

        var targetId = null;
        if (settings.selectId !== undefined && settings.selectId !== null && findTask(settings.selectId)) {
            targetId = String(settings.selectId);
        } else if (state.selectedId && findTask(state.selectedId)) {
            targetId = state.selectedId;
        } else {
            var stored = safeStorageGet(STORAGE_SELECTED);
            if (stored && findTask(stored)) targetId = String(stored);
            else if (tasks.length) targetId = taskKey(tasks[0]);
        }

        renderSidebar();
        updateSyncStatus();

        if (!targetId) {
            resetPreviewForTask();
            resetHistoryForTask(null);
            state.selectedId = null;
            state.detailRendered = false;
            renderDetail();
            if (isMobileLayout() && state.mobileView === 'detail') {
                showMobileList();
            }
            return;
        }

        if (targetId !== state.selectedId || !state.detailRendered) {
            await selectTask(targetId, {
                force: true,
                skipFlush: !!settings.skipFlush || settings.selectId !== undefined,
                preserveScroll: false,
                openDetail: !!settings.openDetail,
                fromUser: !!settings.fromUser
            });
            return;
        }

        var task = findTask(state.selectedId);
        if (!task) return;
        var versionChanged = state.loadedVersion !== null &&
            task.version !== undefined && task.version !== null &&
            String(task.version) !== String(state.loadedVersion);
        var configChanged = !U.configsEqual(task.config, state.loadedAppliedConfig);
        var remoteSource = F.getTaskSource(withPendingDraftName(task));
        var localHasDraft = !!(state.loadedSource && state.loadedSource.hasDraft);
        var draftChanged = remoteSource.hasDraft !== localHasDraft ||
            (remoteSource.hasDraft && !U.configsEqual(remoteSource.config, state.baseConfig)) ||
            (remoteSource.hasDraft && remoteSource.name !== state.loadedTaskName);
        var hasLocalPending = state.dirty || state.savingDraft || state.hasDraftDiff ||
            isFormFocused() || state.applying;

        if (versionChanged || configChanged || draftChanged) {
            if (hasLocalPending) {
                if (versionChanged) {
                    state.serverChangedWhileEditing = true;
                }
                updateHero();
            } else if (!settings.deferReload) {
                loadFormFromTask(task, { preserveScroll: true });
            } else {
                updateHero();
            }
        } else {
            updateHero();
        }
    }

    async function loadTasks(options) {
        var settings = options || {};
        var seq = ++state.pollSeq;
        if (!settings.silent && !settings.force) updateSyncStatus(true);
        try {
            var data = await api('/api/tasks');
            if (seq !== state.pollSeq) return;
            var tasks = extractTasks(data);
            await applyTasks(tasks, settings);
        } catch (error) {
            if (seq !== state.pollSeq) return;
            state.syncError = error.message || '任务列表加载失败';
            updateSyncStatus();
            if (state.loading) {
                state.loading = false;
                state.loadError = state.syncError;
                renderSidebar(true);
                renderDetail();
            }
            if (!settings.silent) {
                U.toast(state.syncError, { type: 'error' });
            }
        }
    }

    function clearDraftTimer() {
        if (state.draftTimer) {
            clearTimeout(state.draftTimer);
            state.draftTimer = null;
        }
    }

    function blockingIssues(issues) {
        return (issues || []).filter(function (issue) {
            return issue.key !== 'task_name';
        });
    }

    function onFormEdited() {
        if (!state.selectedId) return;
        state.editRevision += 1;
        state.dirty = true;
        state.showValidation = true;
        state.conflictMessage = '';
        var form = byId('taskForm');
        if (form) {
            var data = F.read(form, state.baseConfig, { ignoreName: false });
            state.validationIssues = data.issues;
            state.currentConfig = data.config;
            F.showIssues(form, data.issues);
        }
        updateHeroHeader();
        updateSaveUI();
        clearDraftTimer();
        if (!blockingIssues(state.validationIssues).length && !state.applying) {
            state.draftTimer = setTimeout(function () {
                state.draftTimer = null;
                saveDraftNow({ silent: true });
            }, AUTOSAVE_DELAY);
        }
        if (state.tab === 'notify') {
            updatePreviewMetaUI(getFormStyle());
            schedulePreview(PREVIEW_DELAY);
        }
    }

    function updateSaveUI() {
        var saveState = byId('saveState');
        var saveText = byId('saveText');
        var applyBtn = byId('applyBtn');
        var discardBtn = byId('discardBtn');
        var retryBtn = byId('retryDraftBtn');
        var reloadBtn = byId('reloadServerBtn');
        if (!saveState || !saveText) return;
        var hasAnyIssues = state.validationIssues.length > 0;
        var blocking = blockingIssues(state.validationIssues);
        var tone = 'neutral';
        var text = '所有更改已应用';
        var timeLabel = '';
        if (state.lastDraftSavedAt) {
            timeLabel = String(state.lastDraftSavedAt.getHours()).padStart(2, '0') + ':' +
                String(state.lastDraftSavedAt.getMinutes()).padStart(2, '0') + ':' +
                String(state.lastDraftSavedAt.getSeconds()).padStart(2, '0');
        }

        if (state.showValidation && hasAnyIssues && (state.dirty || !state.lastDraftSavedAt)) {
            tone = 'danger';
            text = state.validationIssues[0].message;
        } else if (state.savingDraft) {
            tone = 'blue';
            text = '正在保存草稿…';
        } else if (state.draftError) {
            tone = 'danger';
            text = '草稿保存失败：' + state.draftError;
        } else if (state.dirty && blocking.length) {
            tone = 'danger';
            text = '草稿尚未保存：' + blocking[0].message;
        } else if (state.dirty) {
            tone = 'warning';
            text = '有未保存的更改';
        } else if (state.lastDraftSavedAt) {
            tone = state.hasDraftDiff ? 'blue' : 'success';
            text = (state.hasDraftDiff ? '草稿已自动保存，尚未应用 ' : '已自动保存 ') + timeLabel;
        } else if (state.hasDraftDiff || (state.loadedSource && state.loadedSource.hasDraft)) {
            tone = 'blue';
            text = '已载入草稿，尚未应用';
        } else {
            tone = 'neutral';
            text = '所有更改已应用';
        }

        saveState.className = 'save-state tone-' + tone;
        saveText.textContent = text;
        saveState.title = text;

        if (retryBtn) {
            retryBtn.hidden = !(state.draftError && !state.savingDraft);
        }
        if (discardBtn) {
            discardBtn.disabled = state.applying || !(
                state.dirty || state.hasDraftDiff || state.lastDraftSavedAt ||
                (state.loadedSource && state.loadedSource.hasDraft)
            );
        }
        if (reloadBtn) {
            reloadBtn.hidden = !(state.serverChangedWhileEditing || state.conflictMessage);
            reloadBtn.disabled = state.applying;
        }
        if (applyBtn) {
            applyBtn.disabled = state.applying || (state.showValidation && hasAnyIssues);
            applyBtn.classList.toggle('is-loading', state.applying);
        }
    }

    function saveDraftNow(options) {
        var settings = options || {};
        if (!state.selectedId) return Promise.resolve(false);
        var taskId = state.selectedId;
        var form = byId('taskForm');
        if (!form) return Promise.resolve(false);
        clearDraftTimer();
        var data = F.read(form, state.baseConfig, { ignoreName: false });
        state.validationIssues = data.issues;
        state.currentConfig = data.config;
        var blockers = blockingIssues(data.issues);
        if (blockers.length) {
            if (state.showValidation) F.showIssues(form, data.issues);
            state.draftError = null;
            updateSaveUI();
            return Promise.resolve(false);
        }
        var payloadConfig = U.deepClone(data.config);
        var payloadName = data.name || state.baseName || '未命名任务';
        var revision = state.editRevision;
        var previous = state.draftPromise || Promise.resolve();

        var run = function () {
            state.savingDraft = true;
            state.draftError = null;
            updateSaveUI();
            var request = api('/api/tasks/' + encodeURIComponent(taskId) + '/draft', {
                method: 'PUT',
                body: { name: payloadName, config: payloadConfig },
                keepalive: !!settings.keepalive
            });
            var promise = request.then(function (response) {
                var currentTask = findTask(taskId);
                var appliedName = currentTask ? String(currentTask.name || '') : '';
                var baseName = state.loadedAppliedName || appliedName;
                var serverDraft = response && response.draft !== undefined
                    ? response.draft
                    : (response && response.task ? response.task.draft : null);
                var serverKeepsName = U.isPlainObject(serverDraft) &&
                    U.isPlainObject(serverDraft.config) && !U.isPlainObject(serverDraft.monitor) &&
                    serverDraft.name !== undefined;
                var configDiff = !U.configsEqual(payloadConfig, state.loadedAppliedConfig);
                var nameDiff = !!payloadName && payloadName !== baseName;
                if (nameDiff && !serverKeepsName) {
                    setPendingDraftName(taskId, payloadName, baseName);
                } else {
                    clearPendingDraftName(taskId);
                }
                if (state.selectedId === taskId) {
                    state.savingDraft = false;
                    if (state.editRevision === revision) {
                        state.dirty = false;
                        state.lastDraftSavedAt = new Date();
                        state.hasDraftDiff = configDiff || nameDiff;
                        state.loadedTaskName = payloadName;
                        state.baseName = payloadName;
                        F.setLastTaskName(payloadName);
                        if (state.loadedSource) state.loadedSource.hasDraft = state.hasDraftDiff;
                    } else {
                        state.dirty = true;
                        state.hasDraftDiff = configDiff || nameDiff;
                        state.draftTimer = setTimeout(function () {
                            state.draftTimer = null;
                            saveDraftNow({ silent: true });
                        }, AUTOSAVE_DELAY);
                    }
                    state.baseConfig = U.deepClone(payloadConfig);
                    if (currentTask) {
                        var draftValue = response && response.draft !== undefined ? response.draft : payloadConfig;
                        currentTask.draft = draftValue;
                    }
                    updateHeroHeader();
                    updateSaveUI();
                    renderTaskList();
                }
                return true;
            }).catch(function (error) {
                if (state.selectedId === taskId) {
                    state.savingDraft = false;
                    state.draftError = error.message || '草稿保存失败';
                    state.dirty = true;
                    updateSaveUI();
                    if (!settings.silent) {
                        U.toast(state.draftError, { type: 'error' });
                    }
                }
                return false;
            });
            state.draftPromise = promise.then(function (result) {
                if (state.draftPromise === tracked) state.draftPromise = null;
                return result;
            });
            var tracked = state.draftPromise;
            return promise;
        };

        return previous.then(run, run);
    }

    async function flushDraftForCurrent(options) {
        clearDraftTimer();
        if (!state.selectedId) return true;
        var form = byId('taskForm');
        if (!form) return true;
        if (state.draftPromise) {
            try { await state.draftPromise; } catch (error) { /* Ignore. */ }
        }
        if (!state.dirty) return true;
        if (!findTask(state.selectedId)) return true;
        var blockers = blockingIssues(F.read(form, state.baseConfig, { ignoreName: true }).issues);
        if (blockers.length) return false;
        return saveDraftNow({ silent: true, keepalive: options && options.keepalive });
    }

    async function sendApply(taskId, name, config, version, confirm) {
        var response = await api('/api/tasks/' + encodeURIComponent(taskId), {
            method: 'PUT',
            body: {
                name: name,
                config: config,
                version: version,
                confirm: !!confirm
            }
        });
        if (response && response.requires_confirmation) {
            var confirmError = new Error(response.message || '应用此配置需要确认');
            confirmError.status = 409;
            confirmError.data = response;
            throw confirmError;
        }
        return response || {};
    }

    function focusFirstInvalid() {
        var form = byId('taskForm');
        if (!form) return;
        var invalid = form.querySelector('[aria-invalid="true"]');
        if (invalid && typeof invalid.focus === 'function') {
            invalid.scrollIntoView({ block: 'center', behavior: 'smooth' });
            invalid.focus({ preventScroll: true });
        }
    }

    async function applyTask(options) {
        if (state.applying || !state.selectedId) return;
        var taskId = state.selectedId;
        var form = byId('taskForm');
        if (!form) return;
        var data = F.read(form, state.baseConfig, { ignoreName: false });
        state.showValidation = true;
        state.validationIssues = data.issues;
        state.currentConfig = data.config;
        F.showIssues(form, data.issues);
        if (!data.valid) {
            updateSaveUI();
            focusFirstInvalid();
            U.toast(data.issues[0].message, { type: 'error' });
            return;
        }

        state.applying = true;
        state.conflictMessage = '';
        clearDraftTimer();
        updateSaveUI();
        updateHeroActions();

        try {
            if (state.draftPromise) {
                try { await state.draftPromise; } catch (error) { /* Ignore. */ }
            }
            if (state.selectedId !== taskId) return;

            data = F.read(form, state.baseConfig, { ignoreName: false });
            state.validationIssues = data.issues;
            if (!data.valid) {
                state.showValidation = true;
                F.showIssues(form, data.issues);
                focusFirstInvalid();
                U.toast(data.issues[0].message, { type: 'error' });
                return;
            }

            var task = findTask(taskId);
            var version = state.loadedVersion !== null && state.loadedVersion !== undefined
                ? state.loadedVersion
                : (task && task.version !== undefined ? task.version : null);
            var confirmed = !!(options && options.confirm);
            var applyRevision = state.editRevision;
            var applyResult = null;
            try {
                applyResult = await sendApply(taskId, data.name, data.config, version, confirmed);
            } catch (error) {
                if (error.status === 409 && error.data && error.data.requires_confirmation) {
                    state.applying = false;
                    updateSaveUI();
                    updateHeroActions();
                    var proceed = await U.confirmModal({
                        title: '需要确认重建任务',
                        subtitle: '应用此配置会重新构建任务',
                        icon: 'alert',
                        tone: 'warning',
                        danger: true,
                        message: error.data.message || '应用此配置需要重建任务，运行中的监控会被停止并重新初始化。',
                        details: '确认后将使用新配置重新构建任务。若任务正在运行，会先停止再重新初始化。',
                        confirmText: '仍然应用',
                        cancelText: '暂不应用'
                    });
                    if (!proceed) return;
                    state.applying = true;
                    updateSaveUI();
                    updateHeroActions();
                    data = F.read(form, state.baseConfig, { ignoreName: false });
                    state.validationIssues = data.issues;
                    state.currentConfig = data.config;
                    F.showIssues(form, data.issues);
                    if (!data.valid) {
                        focusFirstInvalid();
                        U.toast(data.issues[0].message, { type: 'error' });
                        return;
                    }
                    applyRevision = state.editRevision;
                    applyResult = await sendApply(taskId, data.name, data.config, version, true);
                    confirmed = true;
                } else if (error.status === 409) {
                    state.conflictMessage = error.message || '配置版本已变更，请先载入最新配置后再应用。';
                    updateHeroAlerts();
                    U.toast(state.conflictMessage, { type: 'error' });
                    return;
                } else {
                    throw error;
                }
            }

            var appliedTask = applyResult && applyResult.task ? normalizeTask(applyResult.task) : null;
            var appliedSnapshot = appliedTask && appliedTask.config
                ? U.deepClone(appliedTask.config)
                : U.deepClone(data.config);
            if (appliedTask && appliedTask.version !== undefined && appliedTask.version !== null) {
                state.loadedVersion = appliedTask.version;
            }
            var editedDuringApply = state.editRevision !== applyRevision;
            var applyError = applyResult && applyResult.error ? String(applyResult.error) : '';
            state.dirty = editedDuringApply;
            state.draftError = null;
            state.hasDraftDiff = editedDuringApply;
            if (!editedDuringApply) state.lastDraftSavedAt = new Date();
            state.serverChangedWhileEditing = false;
            state.conflictMessage = '';
            state.baseConfig = U.deepClone(appliedSnapshot);
            state.loadedAppliedConfig = U.deepClone(appliedSnapshot);
            state.loadedAppliedName = data.name;
            state.baseName = data.name;
            state.loadedTaskName = data.name;
            clearPendingDraftName(taskId);
            if (state.loadedSource) {
                state.loadedSource.hasDraft = false;
                state.loadedSource.name = data.name;
            }
            var localTask = findTask(taskId);
            if (localTask) {
                localTask.name = data.name;
                localTask.config = U.deepClone(appliedSnapshot);
                localTask.draft = null;
                if (appliedTask && appliedTask.version !== undefined && appliedTask.version !== null) {
                    localTask.version = appliedTask.version;
                }
                if (appliedTask && appliedTask.status) localTask.status = appliedTask.status;
            }

            await loadTasks({ force: true, silent: true, deferReload: true });
            var latest = findTask(taskId);
            var stillEditing = state.editRevision !== applyRevision || state.dirty;
            if (state.selectedId === taskId && latest) {
                state.loadedVersion = latest.version;
                if (stillEditing) {
                    state.loadedAppliedName = latest.name || data.name;
                    state.dirty = true;
                    state.hasDraftDiff = true;
                    updateHero();
                    updateSaveUI();
                    onFormEdited();
                } else {
                    loadFormFromTask(latest, { preserveScroll: true });
                }
            }
            if (applyError) {
                U.toast('配置已应用，但任务重建失败：' + applyError, { type: 'error' });
            } else if (stillEditing) {
                U.toast('配置已应用，检测到应用期间的新编辑，尚未保存', { type: 'warning' });
            } else {
                U.toast(confirmed ? '已确认并应用新配置' : '配置已保存并应用', { type: 'success' });
            }
            scheduleHistoryRefresh();
        } catch (error) {
            if (error && error.status === 409 && !(error.data && error.data.requires_confirmation)) {
                state.conflictMessage = error.message || '配置版本已变更，请先载入最新配置后再应用。';
                updateHeroAlerts();
            }
            U.toast(error.message || '应用配置失败', { type: 'error' });
        } finally {
            state.applying = false;
            updateSaveUI();
            updateHeroActions();
        }
    }

    async function reloadServerConfig() {
        if (!state.selectedId) return;
        var current = selectedTask();
        var localPendingName = current ? pendingDraftName(current) : '';
        if (state.dirty || localPendingName) {
            var ok = await U.confirmModal({
                title: '载入最新配置',
                message: '服务器上的配置可能已更新。载入最新配置会覆盖当前未应用的本地编辑。',
                details: '当前本地编辑尚未应用；载入后将以服务器上的配置为准。',
                confirmText: '载入最新配置',
                cancelText: '继续编辑',
                danger: true,
                icon: 'refresh'
            });
            if (!ok) return;
        }
        clearDraftTimer();
        clearPendingDraftName(state.selectedId);
        state.dirty = false;
        state.savingDraft = false;
        state.draftError = null;
        await loadTasks({ force: true, silent: true, deferReload: true });
        var task = selectedTask();
        if (!task) return;
        loadFormFromTask(task, { preserveScroll: true });
        U.toast('已载入服务器上的最新配置', { type: 'success' });
    }

    async function discardDraft() {
        if (!state.selectedId || state.applying) return;
        var task = selectedTask();
        if (!task) return;
        var hasChanges = state.dirty || state.hasDraftDiff || state.lastDraftSavedAt ||
            (state.loadedSource && state.loadedSource.hasDraft);
        if (!hasChanges) return;
        if (state.dirty) {
            var ok = await U.confirmModal({
                title: '还原为已应用配置',
                message: '当前未应用的编辑和草稿将被丢弃，并还原为最近一次保存并应用的配置。',
                confirmText: '还原配置',
                cancelText: '取消',
                danger: true,
                icon: 'restore'
            });
            if (!ok) return;
        }
        clearDraftTimer();
        var taskId = taskKey(task);
        var appliedName = task.name || '';
        var appliedConfig = task.config ? U.deepClone(task.config) : F.createDefaultConfig(appliedName);
        try {
            await api('/api/tasks/' + encodeURIComponent(taskId) + '/draft', {
                method: 'PUT',
                body: { name: appliedName, config: appliedConfig }
            });
        } catch (error) {
            U.toast(error.message || '还原草稿失败', { type: 'error' });
            return;
        }
        clearPendingDraftName(taskId);
        task.draft = U.deepClone(appliedConfig);
        state.dirty = false;
        state.draftError = null;
        state.hasDraftDiff = false;
        state.lastDraftSavedAt = null;
        if (state.loadedSource) state.loadedSource.hasDraft = false;
        loadFormFromTask(task, { preserveScroll: true });
        renderTaskList();
        U.toast('已还原为已应用配置', { type: 'success' });
    }

    function postTrigger(taskId, token) {
        var headers = {};
        if (token) headers.Authorization = 'Bearer ' + token;
        return api('/api/tasks/' + encodeURIComponent(taskId) + '/trigger', {
            method: 'POST',
            headers: headers
        });
    }

    function requestTriggerAuth(taskId, originalError) {
        return new Promise(function (resolve) {
            var settled = false;
            function finish(value) {
                if (settled) return;
                settled = true;
                resolve(value);
            }
            var bodyHtml =
                '<div class="field">' +
                '<label class="field-label" for="triggerAuthToken">API 触发 Token</label>' +
                '<input class="input" id="triggerAuthToken" type="password" autocomplete="new-password" ' +
                'placeholder="输入当前生效的 Token">' +
                '<p class="field-help">该任务在“API 被动触发”中设置了认证 Token。' +
                '此处仅用于本次手动触发，不会写入配置或浏览器存储。</p>' +
                '</div>';
            U.openModal({
                title: '需要 API 触发认证',
                subtitle: originalError && originalError.message ? originalError.message : '认证失败',
                icon: 'key',
                tone: 'blue',
                body: bodyHtml,
                confirmText: '验证并触发',
                cancelText: '取消',
                hideConfirm: false,
                hideCancel: false,
                onConfirm: async function (controller) {
                    var input = byId('triggerAuthToken');
                    var token = input ? input.value.trim() : '';
                    if (!token) {
                        controller.setError('请输入 API 触发 Token');
                        if (input) input.focus();
                        return false;
                    }
                    try {
                        var response = await postTrigger(taskId, token);
                        finish(response || {});
                        return true;
                    } catch (error) {
                        throw new Error(error.message || '认证失败');
                    }
                },
                onClose: function (result) {
                    if (result !== true) finish(null);
                }
            });
        });
    }

    async function performTaskAction(action) {
        if (!state.selectedId || state.actionBusy[action] || state.applying) return;
        var taskId = state.selectedId;
        var labels = {
            start: { fallback: '任务已启动', error: '启动任务失败' },
            stop: { fallback: '任务已停止', error: '停止任务失败' },
            trigger: { fallback: '已发送触发请求', error: '触发任务失败' }
        };
        var label = labels[action];
        if (!label) return;
        state.actionBusy[action] = true;
        updateHeroActions();
        try {
            var response = null;
            try {
                response = await api('/api/tasks/' + encodeURIComponent(taskId) + '/' + action, {
                    method: 'POST'
                });
            } catch (error) {
                if (action === 'trigger' && error.status === 401) {
                    response = await requestTriggerAuth(taskId, error);
                    if (!response) return;
                } else {
                    throw error;
                }
            }
            U.toast(extractMessage(response, label.fallback), { type: 'success' });
            await loadTasks({ force: true, silent: true });
            if (action === 'trigger') {
                scheduleHistoryRefresh();
                setTimeout(function () {
                    if (state.selectedId === taskId) {
                        loadTasks({ silent: true });
                        if (state.tab === 'history') loadHistory(taskId, { silent: true });
                    }
                }, 1200);
            } else {
                scheduleHistoryRefresh();
            }
        } catch (error) {
            U.toast(error.message || label.error, { type: 'error' });
        } finally {
            state.actionBusy[action] = false;
            updateHeroActions();
        }
    }

    async function deleteSelectedTask() {
        var task = selectedTask();
        if (!task || state.applying) return;
        var taskId = taskKey(task);
        var taskName = task.name || '未命名任务';
        var index = state.tasks.findIndex(function (item) { return taskKey(item) === taskId; });
        var nextTask = state.tasks[index + 1] || state.tasks[index - 1] || null;
        var nextId = nextTask ? taskKey(nextTask) : null;
        var ok = await U.confirmModal({
            title: '删除任务',
            subtitle: '此操作不可撤销',
            message: '确定要删除“' + taskName + '”吗？',
            details: '任务配置、草稿与历史记录将被删除；如果任务正在运行，会先停止监控。',
            confirmText: '删除任务',
            cancelText: '取消',
            danger: true,
            icon: 'trash'
        });
        if (!ok) return;
        clearDraftTimer();
        try {
            await api('/api/tasks/' + encodeURIComponent(taskId), { method: 'DELETE' });
        } catch (error) {
            U.toast(error.message || '删除任务失败', { type: 'error' });
            return;
        }
        clearPendingDraftName(taskId);
        U.toast('任务已删除', { type: 'success' });
        state.selectedId = null;
        resetFormState();
        resetPreviewForTask();
        state.history = [];
        state.historyLoaded = false;
        state.historyTaskId = null;
        await loadTasks({ force: true, silent: true, selectId: nextId || undefined, skipFlush: true });
    }

    function getFormStyle() {
        var form = byId('taskForm');
        var radio = form ? form.querySelector('input[data-config="generic_webhook.style"]:checked') : null;
        return radio ? radio.value : 'custom';
    }

    function updatePreviewMetaUI(styleOverride) {
        var style = styleOverride || getFormStyle();
        state.preview.style = style;
        var badge = byId('previewStyleBadge');
        var rawBtn = byId('previewRawBtn');
        var copyBtn = byId('previewCopyBtn');
        var generateBtn = byId('previewGenerateBtn');
        if (badge) badge.textContent = F.getStyleLabel(style);
        if (rawBtn) {
            rawBtn.hidden = style !== 'markdown';
            rawBtn.textContent = state.preview.raw ? '查看渲染' : '查看原文';
        }
        if (copyBtn) copyBtn.disabled = state.preview.loading || !state.preview.content;
        if (generateBtn) {
            generateBtn.disabled = state.preview.loading;
            generateBtn.classList.toggle('is-loading', state.preview.loading);
        }
    }

    function renderPreview() {
        var body = byId('previewBody');
        if (!body) return;
        var preview = state.preview;
        var html = '';
        if (preview.loading) {
            html =
                '<div class="preview-loading">' +
                '<div class="skeleton skeleton-line" style="width:42%"></div>' +
                '<div class="skeleton skeleton-line" style="width:86%"></div>' +
                '<div class="skeleton skeleton-line" style="width:72%"></div>' +
                '<div class="skeleton skeleton-line" style="width:58%"></div>' +
                '</div>';
        } else if (preview.error) {
            html =
                '<div class="preview-error" role="alert">' + icon('alert', 17) +
                '<div>' + escapeHtml(preview.error) + '</div></div>';
        } else if (!preview.content) {
            html =
                '<div class="preview-placeholder">' + icon('eye', 22) +
                '<p>选择样式或编辑配置后自动生成预览</p></div>';
        } else if (preview.style === 'markdown' && !preview.raw) {
            html =
                '<div class="qq-bubble">' +
                '<div class="qq-bubble-head"><span class="qq-avatar">TN</span>' +
                '<div class="qq-bubble-meta"><strong>TaskNya</strong><span>官方 Bot · Markdown 预览</span></div></div>' +
                '<div class="qq-content md-body">' + U.renderMarkdown(preview.content) + '</div>' +
                '</div>';
        } else if (preview.style === 'text') {
            html =
                '<div class="qq-bubble">' +
                '<div class="qq-bubble-head"><span class="qq-avatar">TN</span>' +
                '<div class="qq-bubble-meta"><strong>TaskNya</strong><span>普通用户 · 简洁文本预览</span></div></div>' +
                '<div class="qq-content qq-text">' + escapeHtml(preview.content) + '</div>' +
                '</div>';
        } else {
            var shown = preview.content;
            try {
                shown = JSON.stringify(JSON.parse(preview.content), null, 2);
            } catch (error) {
                shown = preview.content;
            }
            html = '<pre class="preview-code">' + escapeHtml(shown) + '</pre>';
        }
        body.innerHTML = html;
        updatePreviewMetaUI(preview.style);
    }

    function schedulePreview(delay) {
        clearTimeout(state.previewTimer);
        if (!state.selectedId) return;
        state.previewTimer = setTimeout(function () {
            state.previewTimer = null;
            if (state.tab === 'notify' && state.selectedId) {
                generatePreview({ manual: false });
            }
        }, delay === undefined ? PREVIEW_DELAY : delay);
    }

    async function generatePreview(options) {
        var settings = options || {};
        if (!state.selectedId) return;
        if (!settings.manual && state.tab !== 'notify') return;
        var taskId = state.selectedId;
        var form = byId('taskForm');
        if (!form) return;
        var data = F.read(form, state.baseConfig, { ignoreName: true });
        if (data.issues.length) {
            state.preview.seq += 1;
            state.preview.loading = false;
            state.preview.error = '请先修正配置中的格式错误：' + data.issues[0].message;
            state.preview.content = '';
            state.preview.forTaskId = taskId;
            renderPreview();
            return;
        }
        var seq = ++state.preview.seq;
        var style = data.config.generic_webhook && data.config.generic_webhook.style
            ? data.config.generic_webhook.style
            : 'custom';
        state.preview.loading = true;
        state.preview.error = '';
        state.preview.style = style;
        state.preview.forTaskId = taskId;
        if (style !== 'markdown') state.preview.raw = false;
        renderPreview();
        try {
            var response = await api('/api/tasks/preview', {
                method: 'POST',
                body: { config: data.config }
            });
            if (seq !== state.preview.seq || state.selectedId !== taskId) return;
            var content = response && response.content !== undefined ? response.content : '';
            if (content === null || content === undefined) content = '';
            if (typeof content !== 'string') {
                try { content = JSON.stringify(content, null, 2); } catch (error) { content = String(content); }
            }
            state.preview.loading = false;
            state.preview.content = content;
            state.preview.error = '';
            state.preview.style = style;
            renderPreview();
        } catch (error) {
            if (seq !== state.preview.seq || state.selectedId !== taskId) return;
            state.preview.loading = false;
            state.preview.content = '';
            state.preview.error = error.message || '预览生成失败';
            renderPreview();
        }
    }

    function handleStyleChanged() {
        var style = getFormStyle();
        clearTimeout(state.previewTimer);
        state.previewTimer = null;
        state.preview.error = '';
        state.preview.style = style;
        state.preview.raw = false;
        updatePreviewMetaUI(style);
        if (state.tab === 'notify') {
            generatePreview({ manual: false });
        } else {
            state.preview.seq += 1;
            state.preview.loading = false;
            state.preview.content = '';
            renderPreview();
        }
    }

    function copyPreview() {
        if (!state.preview.content) return;
        U.copyText(state.preview.content).then(function (ok) {
            U.toast(ok ? '已复制预览内容' : '复制失败，请手动选择文本复制', {
                type: ok ? 'success' : 'error'
            });
        });
    }

    function togglePreviewRaw() {
        if (state.preview.style !== 'markdown') return;
        state.preview.raw = !state.preview.raw;
        renderPreview();
    }

    function getTestNotifyButtons() {
        return Array.prototype.slice.call(
            document.querySelectorAll('#previewPanel [data-action="test-notification"]')
        );
    }

    function updateTestNotifyUI() {
        var busy = state.testNotify.busy || state.testNotify.confirming;
        getTestNotifyButtons().forEach(function (button) {
            var active = busy && state.testNotify.channel === button.dataset.channel;
            button.disabled = busy;
            button.classList.toggle('is-loading', state.testNotify.busy && active);
            if (state.testNotify.busy && active) {
                button.setAttribute('aria-busy', 'true');
            } else {
                button.removeAttribute('aria-busy');
            }
        });
    }

    function setTestNotifyStatus(message, tone, taskId) {
        if (taskId && state.selectedId !== taskId) return;
        var status = byId('testNotifyStatus');
        if (!status) return;
        status.textContent = message || '';
        status.hidden = !message;
        status.className = 'preview-test-status' + (tone ? ' is-' + tone : '');
    }

    async function testNotification(channel) {
        if (!channel || !state.selectedId) return;
        if (state.testNotify.busy || state.testNotify.confirming) return;
        var taskId = state.selectedId;
        var label = channel;
        var button = document.querySelector('#previewPanel [data-action="test-notification"][data-channel="' + channel + '"]');
        if (button && button.dataset.channelLabel) label = button.dataset.channelLabel;
        state.testNotify.confirming = true;
        state.testNotify.channel = channel;
        state.testNotify.taskId = taskId;
        updateTestNotifyUI();
        var confirmed = false;
        try {
            confirmed = await U.confirmModal({
                title: '测试推送 · ' + label,
                subtitle: '真实发送当前表单，不保存、不触发监控',
                icon: 'send',
                tone: 'blue',
                danger: false,
                message: '将真实发送当前表单到「' + label + '」渠道（包含尚未保存的修改）。',
                details: '本次仅发送一条测试消息，不会保存配置，也不会触发监控或任务执行。',
                confirmText: '确认发送',
                cancelText: '取消'
            });
        } finally {
            state.testNotify.confirming = false;
            state.testNotify.channel = null;
            state.testNotify.taskId = null;
            updateTestNotifyUI();
        }
        if (!confirmed || state.selectedId !== taskId) return;
        var form = byId('taskForm');
        if (!form) return;
        var data;
        try {
            data = F.read(form, state.baseConfig, { ignoreName: true });
        } catch (error) {
            U.toast(error && error.message ? error.message : '读取当前表单失败', { type: 'error' });
            return;
        }
        state.testNotify.busy = true;
        state.testNotify.channel = channel;
        state.testNotify.taskId = taskId;
        updateTestNotifyUI();
        setTestNotifyStatus('正在发送测试消息到「' + label + '」…', 'pending', taskId);
        try {
            var response = await api(
                '/api/tasks/' + encodeURIComponent(taskId) + '/test-notification/' + encodeURIComponent(channel),
                { method: 'POST', body: { config: data.config } }
            );
            var success = !!(response && response.status === 'success');
            var message = response && typeof response.message === 'string' && response.message
                ? response.message
                : (success ? '测试推送已发送' : '测试推送失败');
            U.toast(message, { type: success ? 'success' : 'error' });
            setTestNotifyStatus(message, success ? 'success' : 'error', taskId);
        } catch (error) {
            var errorMessage = error && error.message ? error.message : '测试推送失败';
            U.toast(errorMessage, { type: 'error' });
            setTestNotifyStatus(errorMessage, 'error', taskId);
        } finally {
            state.testNotify.busy = false;
            state.testNotify.channel = null;
            state.testNotify.taskId = null;
            updateTestNotifyUI();
        }
    }

    async function loadHistory(taskId, options) {
        var settings = options || {};
        var id = taskId || state.selectedId;
        if (!id) return;
        var seq = ++state.historySeq;
        state.historyTaskId = String(id);
        state.historyLoading = !(settings.silent && state.history.length);
        state.historyError = null;
        updateHistoryCount();
        if (state.tab === 'history' && state.selectedId === String(id)) renderHistoryPanel();
        try {
            var response = await api('/api/tasks/' + encodeURIComponent(id) + '/history');
            if (seq !== state.historySeq || state.selectedId !== String(id)) return;
            var list = response && Array.isArray(response.history)
                ? response.history
                : (Array.isArray(response) ? response : []);
            state.history = list;
            state.historyLoaded = true;
            state.historyLoading = false;
            state.historyError = null;
            updateHistoryCount();
            if (state.tab === 'history' && state.selectedId === String(id)) renderHistoryPanel();
        } catch (error) {
            if (seq !== state.historySeq) return;
            state.historyLoading = false;
            state.historyLoaded = true;
            state.historyError = error.message || '历史日志加载失败';
            updateHistoryCount();
            if (state.tab === 'history' && state.selectedId === String(id)) renderHistoryPanel();
        }
    }

    function scheduleHistoryRefresh() {
        if (!state.selectedId) return;
        var id = state.selectedId;
        if (state.tab === 'history') {
            loadHistory(id, { silent: true });
            setTimeout(function () {
                if (state.selectedId === id && state.tab === 'history') {
                    loadHistory(id, { silent: true });
                }
            }, 1000);
        } else {
            state.historyLoaded = false;
        }
    }

    function historyTimeValue(value) {
        var date = U.parseDateValue(value);
        return date ? date.getTime() : 0;
    }

    function formatReportFile(file, tag, tone) {
        if (typeof file === 'string') {
            return (
                '<div class="report-file"><span class="badge tone-' + tone + '">' + tag + '</span>' +
                '<span class="report-file-path">' + escapeHtml(file) + '</span></div>'
            );
        }
        if (!U.isPlainObject(file)) return '';
        var filePath = file.path || file.name || '';
        var sizeText = file.size_str || (file.is_dir ? '目录' : '');
        var action = file.action || '';
        return (
            '<div class="report-file">' +
            '<span class="badge tone-' + tone + '">' + tag + '</span>' +
            '<div style="flex:1;min-width:0">' +
            '<div class="report-file-path">' + escapeHtml(filePath) + '</div>' +
            (action ? '<div class="report-file-action">' + escapeHtml(action) + '</div>' : '') +
            '</div>' +
            (sizeText ? '<span class="report-file-size">' + escapeHtml(sizeText) + '</span>' : '') +
            '</div>'
        );
    }

    function renderReport(report) {
        if (report === null || report === undefined || report === '') return '';
        if (typeof report === 'string') {
            var trimmed = report.trim();
            if (!trimmed) return '';
            return (
                '<details class="report-details"><summary>查看扫描报告</summary>' +
                '<pre class="delivery-raw">' + escapeHtml(trimmed) + '</pre></details>'
            );
        }
        if (!U.isPlainObject(report)) return '';
        var added = Array.isArray(report.added_files) ? report.added_files : [];
        var removed = Array.isArray(report.removed_files) ? report.removed_files : [];
        var modified = Array.isArray(report.modified_files) ? report.modified_files : [];
        var addedCount = Number(report.added_count !== undefined ? report.added_count : added.length) || 0;
        var removedCount = Number(report.removed_count !== undefined ? report.removed_count : removed.length) || 0;
        var modifiedCount = Number(report.modified_count !== undefined ? report.modified_count : modified.length) || 0;
        var total = Number(report.total_changes !== undefined ? report.total_changes : (addedCount + removedCount + modifiedCount)) || 0;
        var actions = Array.isArray(report.actions) ? report.actions : [];
        var summary = report.summary ? String(report.summary) : '';
        if (!summary && !total && !added.length && !removed.length && !modified.length && !actions.length &&
            !report.scan_path && !report.timestamp && !Object.keys(report).length) {
            return '';
        }
        var summaryText = summary || ('共 ' + U.formatNumber(total) + ' 项变化');
        var chips = [];
        chips.push('<span class="badge tone-success">新增 ' + escapeHtml(U.formatNumber(addedCount)) + '</span>');
        chips.push('<span class="badge tone-danger">删除 ' + escapeHtml(U.formatNumber(removedCount)) + '</span>');
        chips.push('<span class="badge tone-warning">修改 ' + escapeHtml(U.formatNumber(modifiedCount)) + '</span>');
        if (total) chips.push('<span class="badge tone-blue">总计 ' + escapeHtml(U.formatNumber(total)) + '</span>');
        if (report.scan_path) {
            chips.push('<span class="meta-pill" title="' + escapeAttr(report.scan_path) + '">' +
                icon('folder', 12) + escapeHtml(String(report.scan_path)) + '</span>');
        }
        if (report.timestamp) {
            chips.push('<span class="meta-pill">' + escapeHtml(U.formatDateTime(report.timestamp)) + '</span>');
        }
        var groups = [
            { title: '新增文件', items: added, tone: 'success', tag: '新增' },
            { title: '删除文件', items: removed, tone: 'danger', tag: '删除' },
            { title: '修改文件', items: modified, tone: 'warning', tag: '修改' }
        ].filter(function (group) { return group.items.length > 0; });
        var groupsHtml = groups.length
            ? '<div class="report-grid">' + groups.map(function (group) {
                return (
                    '<div class="report-group">' +
                    '<div class="report-group-title"><span>' + escapeHtml(group.title) + '</span>' +
                    '<span class="badge tone-' + group.tone + '">' + group.items.length + '</span></div>' +
                    '<div class="report-file-list">' +
                    group.items.map(function (file) { return formatReportFile(file, group.tag, group.tone); }).join('') +
                    '</div></div>'
                );
            }).join('') + '</div>'
            : '';
        var actionsHtml = actions.length
            ? '<div class="report-actions">' + actions.map(function (action) {
                return '<span class="badge tone-indigo">建议：' + escapeHtml(action) + '</span>';
            }).join('') + '</div>'
            : '';
        var rawJson = '';
        try { rawJson = JSON.stringify(report, null, 2); } catch (error) { rawJson = ''; }
        return (
            '<details class="report-details">' +
            '<summary>查看扫描报告 · ' + escapeHtml(summaryText) + '</summary>' +
            '<div class="report-summary-chips">' + chips.join('') + '</div>' +
            groupsHtml + actionsHtml +
            (rawJson ? '<details class="raw-details"><summary>原始报告数据</summary><pre>' +
                escapeHtml(rawJson) + '</pre></details>' : '') +
            '</details>'
        );
    }

    function deliveryItems(delivery) {
        if (Array.isArray(delivery)) return delivery;
        if (!U.isPlainObject(delivery)) return [];
        var keys = ['results', 'channels', 'items', 'notifiers', 'deliveries'];
        for (var i = 0; i < keys.length; i += 1) {
            var value = delivery[keys[i]];
            if (Array.isArray(value)) return value;
            if (U.isPlainObject(value)) {
                return Object.keys(value).map(function (key) {
                    var item = value[key];
                    if (U.isPlainObject(item)) return Object.assign({ name: key }, item);
                    if (typeof item === 'boolean') return { name: key, success: item };
                    return { name: key, success: true, message: String(item) };
                });
            }
        }
        return [];
    }

    function itemDeliveryState(item) {
        if (!U.isPlainObject(item)) return item ? true : false;
        if (item.success !== undefined) return !!item.success;
        if (item.ok !== undefined) return !!item.ok;
        if (item.sent !== undefined) return !!item.sent;
        if (item.skipped || item.disabled) return null;
        var status = String(item.status || item.result || '').toLowerCase();
        if (/fail|error|失败|异常/.test(status)) return false;
        if (/skip|disabled|未启用|跳过/.test(status)) return null;
        return undefined;
    }

    function getDeliveryInfo(delivery) {
        if (delivery === null || delivery === undefined || delivery === '') {
            return { tone: 'neutral', label: '未记录投递', html: '', raw: '' };
        }
        if (typeof delivery === 'boolean') {
            return {
                tone: delivery ? 'success' : 'danger',
                label: delivery ? '已送达' : '投递失败',
                html: '',
                raw: ''
            };
        }
        if (typeof delivery === 'string') {
            var low = delivery.toLowerCase();
            if (/fail|error|失败|异常/.test(low)) return { tone: 'danger', label: '投递失败', html: '', raw: delivery };
            if (/success|ok|sent|delivered|成功|已发送|已送达/.test(low)) {
                return { tone: 'success', label: '已送达', html: '', raw: delivery };
            }
            return { tone: 'blue', label: '已记录投递', html: '', raw: delivery };
        }
        var items = deliveryItems(delivery);
        var states = items.map(itemDeliveryState);
        var failures = states.filter(function (value) { return value === false; }).length;
        var successes = states.filter(function (value) { return value === true; }).length;
        var tone = 'blue';
        var label = '已记录投递';
        if (items.length) {
            if (failures > 0) {
                tone = 'danger';
                label = successes > 0 ? '部分投递失败' : '投递失败';
            } else if (successes > 0) {
                tone = 'success';
                label = '已送达 ' + successes + '/' + items.length;
            } else {
                label = '已处理投递';
            }
        } else if (U.isPlainObject(delivery)) {
            var single = itemDeliveryState(delivery);
            if (single === true) {
                tone = 'success';
                label = '已送达';
            } else if (single === false) {
                tone = 'danger';
                label = '投递失败';
            } else if (delivery.error) {
                tone = 'danger';
                label = '投递失败';
            } else if (delivery.message && typeof delivery.message === 'string') {
                label = delivery.message.length > 24 ? delivery.message.slice(0, 24) + '…' : delivery.message;
            }
        }
        var chips = items.map(function (item, index) {
            var entry = U.isPlainObject(item) ? item : {};
            var stateValue = itemDeliveryState(item);
            var itemTone = stateValue === false ? 'danger' : stateValue === true ? 'success' : 'neutral';
            var itemName = entry.channel || entry.name || entry.type || entry.notifier || ('渠道 ' + (index + 1));
            var message = entry.error || entry.message || entry.detail || '';
            var itemIcon = stateValue === false ? 'alert' : stateValue === true ? 'checkCircle' : 'info';
            return (
                '<span class="delivery-chip tone-' + itemTone + '" title="' + escapeAttr(message) + '">' +
                icon(itemIcon, 13) + escapeHtml(String(itemName)) +
                (stateValue === false ? ' 失败' : stateValue === true ? ' 成功' : '') +
                (message ? '<small>' + escapeHtml(String(message).slice(0, 48)) + '</small>' : '') +
                '</span>'
            );
        }).join('');
        var raw = '';
        if (U.isPlainObject(delivery) || Array.isArray(delivery)) {
            try { raw = JSON.stringify(delivery, null, 2); } catch (error) { raw = ''; }
        } else {
            raw = String(delivery);
        }
        return {
            tone: tone,
            label: label,
            html: chips ? '<div class="delivery-list">' + chips + '</div>' : '',
            raw: raw
        };
    }

    function renderHistoryItem(item) {
        var entry = U.isPlainObject(item) ? item : {};
        var timestamp = entry.timestamp;
        var timeText = U.formatDateTime(timestamp);
        var method = entry.method || entry.trigger || '触发';
        var detail = entry.detail || entry.message || '';
        var delivery = getDeliveryInfo(entry.delivery);
        var reportHtml = renderReport(entry.report);
        var rawDeliveryHtml = delivery.raw
            ? '<details class="raw-details"><summary>查看投递详情</summary>' +
              '<pre class="delivery-raw">' + escapeHtml(delivery.raw) + '</pre></details>'
            : '';
        return (
            '<article class="card history-item">' +
            '<div class="history-item-top">' +
            '<div class="history-time">' +
            '<span class="status-dot tone-blue"></span>' +
            (timestamp ? '<time datetime="' + escapeAttr(String(timestamp)) + '">' + escapeHtml(timeText) + '</time>'
                : '<span>时间未知</span>') +
            '</div>' +
            '<div class="history-badges">' +
            '<span class="badge tone-neutral">' + escapeHtml(String(method)) + '</span>' +
            '<span class="badge tone-' + delivery.tone + '">' +
            icon(delivery.tone === 'success' ? 'checkCircle' : delivery.tone === 'danger' ? 'alert' : 'info', 12) +
            escapeHtml(delivery.label) + '</span>' +
            '</div>' +
            '</div>' +
            (detail ? '<p class="history-detail">' + escapeHtml(String(detail)) + '</p>' : '') +
            delivery.html +
            reportHtml +
            rawDeliveryHtml +
            '</article>'
        );
    }

    function renderHistoryPanel() {
        var container = byId('panel-history');
        if (!container) return;
        var count = state.historyLoaded ? state.history.length : 0;
        var head =
            '<div class="panel-head">' +
            '<div><h2>历史日志</h2><p>记录每次扫描、触发详情与通知投递结果</p></div>' +
            '<div class="panel-head-actions">' +
            '<span class="count-pill">' + (state.historyLoaded ? count + ' 条记录' : '加载中') + '</span>' +
            '<button type="button" class="btn btn-secondary btn-sm" data-action="refresh-history">' +
            icon('refresh', 14) + ' 刷新</button>' +
            '</div>' +
            '</div>';
        var content = '';
        if (state.historyLoading && !state.history.length) {
            content =
                '<div class="history-list">' +
                '<div class="card loading-card"><div class="skeleton skeleton-line" style="width:30%"></div>' +
                '<div class="skeleton skeleton-line"></div><div class="skeleton skeleton-line"></div></div>' +
                '<div class="card loading-card"><div class="skeleton skeleton-line" style="width:30%"></div>' +
                '<div class="skeleton skeleton-line"></div><div class="skeleton skeleton-line"></div></div>' +
                '</div>';
        } else if (state.historyError && !state.history.length) {
            content =
                '<div class="card empty-panel">' +
                '<span class="empty-panel-icon tone-danger">' + icon('alert', 24) + '</span>' +
                '<h3>历史日志加载失败</h3><p>' + escapeHtml(state.historyError) + '</p>' +
                '<button type="button" class="btn btn-secondary btn-sm" data-action="refresh-history">' +
                icon('refresh', 14) + ' 重试</button></div>';
        } else if (!state.history.length) {
            content =
                '<div class="card empty-panel">' +
                '<span class="empty-panel-icon">' + icon('history', 24) + '</span>' +
                '<h3>暂无触发记录</h3>' +
                '<p>任务触发后，这里会显示扫描结果、变化文件列表与通知投递状态。</p>' +
                '</div>';
        } else {
            var sorted = state.history.slice().sort(function (a, b) {
                return historyTimeValue(b && b.timestamp) - historyTimeValue(a && a.timestamp);
            });
            content =
                (state.historyError
                    ? '<div class="alert-banner warning tone-warning" style="margin-bottom:10px">' +
                      '<span class="alert-banner-icon">' + icon('info', 17) + '</span>' +
                      '<div class="alert-banner-body"><div class="alert-banner-text">刷新失败：' +
                      escapeHtml(state.historyError) + '，当前显示上一次结果。</div></div></div>'
                    : '') +
                '<div class="history-list">' + sorted.map(renderHistoryItem).join('') + '</div>';
        }
        container.innerHTML = head + content;
        updateHistoryCount();
    }

    async function openNewTaskModal() {
        if (state.applying) return;
        if (state.selectedId && (state.dirty || state.savingDraft)) {
            var flushed = await flushDraftForCurrent({ silent: true });
            if (flushed === false) {
                U.toast('当前任务的草稿尚未保存，请先修正格式错误或重试保存后再新建任务', { type: 'error' });
                focusFirstInvalid();
                return;
            }
        }
        var presetOptions = F.PRESETS.map(function (preset) {
            return '<option value="' + escapeAttr(preset.id) + '">' + escapeHtml(preset.label) + '</option>';
        }).join('');
        var firstPreset = F.PRESETS[0];
        var bodyHtml =
            '<div class="field" data-field-for="new_task_name">' +
            '<div class="field-label-row"><label class="field-label" for="newTaskName">任务名称</label></div>' +
            '<input class="input" id="newTaskName" type="text" placeholder="例如：训练任务完成监控" maxlength="120" ' +
            'autocomplete="off" autofocus aria-required="true">' +
            '<p class="field-error" id="newTaskError"></p>' +
            '</div>' +
            '<div class="field">' +
            '<div class="field-label-row"><label class="field-label" for="newTaskPreset">起始模板</label></div>' +
            '<select class="select" id="newTaskPreset">' + presetOptions + '</select>' +
            '<div class="preset-summary" id="newTaskPresetDesc">' + escapeHtml(firstPreset.description) + '</div>' +
            '</div>' +
            '<div class="new-task-note">' + icon('info', 15) +
            '<span>创建后会立即进入任务详情。所有修改会自动保存为草稿，点击“保存并应用”后才会生效。</span></div>';

        U.openModal({
            title: '新建任务',
            subtitle: '选择一个起始模板，创建后可继续调整全部配置',
            icon: 'plus',
            tone: 'blue',
            size: 'md',
            body: bodyHtml,
            confirmText: '创建任务',
            cancelText: '取消',
            onOpen: function (controller) {
                var nameInput = byId('newTaskName');
                var nameError = byId('newTaskError');
                var presetSelect = byId('newTaskPreset');
                var presetDesc = byId('newTaskPresetDesc');
                if (presetSelect && presetDesc) {
                    presetSelect.addEventListener('change', function () {
                        var preset = F.getPreset(presetSelect.value);
                        presetDesc.textContent = preset.description;
                    });
                }
                if (nameInput && nameError) {
                    nameInput.addEventListener('input', function () {
                        if (nameInput.value.trim()) {
                            nameError.textContent = '';
                            nameError.classList.remove('is-visible');
                        }
                    });
                    nameInput.addEventListener('keydown', function (event) {
                        if (event.key === 'Enter') {
                            event.preventDefault();
                            if (controller.confirmBtn && !controller.confirmBtn.disabled) controller.confirmBtn.click();
                        }
                    });
                }
            },
            onConfirm: async function () {
                var nameInput = byId('newTaskName');
                var nameError = byId('newTaskError');
                var name = nameInput ? nameInput.value.trim() : '';
                if (!name) {
                    if (nameError) {
                        nameError.textContent = '请输入任务名称';
                        nameError.classList.add('is-visible');
                    }
                    if (nameInput) nameInput.focus();
                    return false;
                }
                var presetSelect = byId('newTaskPreset');
                var presetId = presetSelect ? presetSelect.value : 'blank';
                var config = F.createConfigFromPreset(presetId, name);
                var response = await api('/api/tasks', {
                    method: 'POST',
                    body: { name: name, config: config }
                });
                var newId = response && response.id !== undefined && response.id !== null
                    ? String(response.id)
                    : null;
                U.toast('任务已创建', { type: 'success' });
                setTimeout(async function () {
                    state.tab = 'config';
                    await loadTasks({
                        force: true,
                        silent: true,
                        selectId: newId || undefined,
                        skipFlush: true,
                        openDetail: true,
                        fromUser: true
                    });
                    if (!newId) {
                        var matches = state.tasks.filter(function (task) { return task.name === name; });
                        var created = matches.length ? matches[matches.length - 1] : null;
                        if (created) {
                            await selectTask(taskKey(created), {
                                force: true,
                                skipFlush: true,
                                openDetail: true,
                                fromUser: true
                            });
                        }
                    }
                }, 0);
                return true;
            }
        });
    }

    function clearTaskSearch() {
        var input = byId('taskSearch');
        var clearBtn = byId('clearSearch');
        if (input) {
            input.value = '';
            input.focus();
        }
        state.search = '';
        if (clearBtn) clearBtn.hidden = true;
        renderTaskList(true);
        updateTaskCount();
    }

    function moveTaskFocus(direction) {
        var list = byId('taskList');
        if (!list) return;
        var items = Array.prototype.slice.call(list.querySelectorAll('.task-item'));
        if (!items.length) return;
        var active = document.activeElement && document.activeElement.closest
            ? document.activeElement.closest('.task-item')
            : null;
        var currentIndex = active ? items.indexOf(active) : -1;
        var nextIndex;
        if (direction === 'home') nextIndex = 0;
        else if (direction === 'end') nextIndex = items.length - 1;
        else if (direction === 'down') nextIndex = Math.min(items.length - 1, currentIndex + 1);
        else nextIndex = Math.max(0, currentIndex - 1);
        var nextItem = items[nextIndex];
        if (!nextItem) return;
        var nextId = nextItem.dataset.taskId;
        selectTask(nextId, { fromUser: false }).then(function (changed) {
            if (!changed) return;
            var refreshed = byId('taskList');
            if (!refreshed) return;
            var candidates = refreshed.querySelectorAll('.task-item');
            for (var i = 0; i < candidates.length; i += 1) {
                if (candidates[i].dataset.taskId === nextId) {
                    candidates[i].focus();
                    break;
                }
            }
        });
    }

    function handleDocumentClick(event) {
        var target = event.target && event.target.closest
            ? event.target.closest('[data-action], [data-toggle-card]')
            : null;
        if (!target) return;
        var action = target.dataset.action || (target.dataset.toggleCard ? 'toggle-card' : '');
        var form = byId('taskForm');
        if (form && form.contains(target)) {
            var result = F.handleClick(event, form);
            if (result.handled) {
                if (result.dirty) onFormEdited();
                return;
            }
        }

        if (action === 'select-task') {
            event.preventDefault();
            selectTask(target.dataset.taskId, { openDetail: true, fromUser: true });
        } else if (action === 'mobile-back') {
            event.preventDefault();
            navigateBackToList();
        } else if (action === 'new-task') {
            event.preventDefault();
            openNewTaskModal();
        } else if (action === 'clear-search') {
            event.preventDefault();
            clearTaskSearch();
        } else if (action === 'retry-load') {
            event.preventDefault();
            loadTasks({ force: true, silent: false });
        } else if (action === 'switch-tab') {
            event.preventDefault();
            setTab(target.dataset.tab);
        } else if (action === 'start-task') {
            event.preventDefault();
            performTaskAction('start');
        } else if (action === 'stop-task') {
            event.preventDefault();
            performTaskAction('stop');
        } else if (action === 'trigger-task') {
            event.preventDefault();
            performTaskAction('trigger');
        } else if (action === 'delete-task') {
            event.preventDefault();
            deleteSelectedTask();
        } else if (action === 'apply-task') {
            event.preventDefault();
            applyTask();
        } else if (action === 'discard-draft') {
            event.preventDefault();
            discardDraft();
        } else if (action === 'retry-draft') {
            event.preventDefault();
            var activeForm = byId('taskForm');
            if (activeForm) {
                var data = F.read(activeForm, state.baseConfig, { ignoreName: false });
                var blockers = blockingIssues(data.issues);
                if (blockers.length) {
                    state.showValidation = true;
                    state.validationIssues = data.issues;
                    F.showIssues(activeForm, data.issues);
                    updateSaveUI();
                    U.toast(blockers[0].message, { type: 'error' });
                    return;
                }
            }
            saveDraftNow({ silent: false });
        } else if (action === 'reload-server') {
            event.preventDefault();
            reloadServerConfig();
        } else if (action === 'preview-generate') {
            event.preventDefault();
            generatePreview({ manual: true });
        } else if (action === 'preview-copy') {
            event.preventDefault();
            copyPreview();
        } else if (action === 'preview-toggle-raw') {
            event.preventDefault();
            togglePreviewRaw();
        } else if (action === 'test-notification') {
            event.preventDefault();
            testNotification(target.dataset.channel);
        } else if (action === 'refresh-history' || action === 'retry-history') {
            event.preventDefault();
            if (state.selectedId) loadHistory(state.selectedId);
        }
    }

    function handleDocumentInput(event) {
        var form = byId('taskForm');
        var target = event.target;
        if (!form || !target || !form.contains(target)) return;
        if (target.matches && target.matches('input[type="checkbox"], input[type="radio"], select')) return;
        var result = F.handleInput(event, form);
        if (result.handled && result.dirty) onFormEdited();
    }

    function handleDocumentChange(event) {
        var form = byId('taskForm');
        var target = event.target;
        if (!form || !target || !form.contains(target)) return;
        if (target.id === 'taskNameInput') {
            F.handleInput(event, form);
        }
        var result = F.handleChange(event, form);
        if (!result || !result.handled) return;
        if (result.dirty) onFormEdited();
        if (target.matches && target.matches('input[data-config="generic_webhook.style"]')) {
            handleStyleChanged();
        } else if (target.matches && target.matches('input[data-config="monitor.check_directory_source"]')) {
            updateHeroSubtitle();
        }
    }

    function handleDocumentKeydown(event) {
        var target = event.target;
        var form = byId('taskForm');

        if ((event.metaKey || event.ctrlKey) && !event.altKey && String(event.key).toLowerCase() === 's') {
            if (document.querySelector('.modal-overlay')) return;
            if (state.selectedId && form) {
                event.preventDefault();
                applyTask();
            }
            return;
        }

        if (form && target && form.contains(target)) {
            var formResult = F.handleKeydown(event, form);
            if (formResult.handled) {
                if (formResult.dirty) onFormEdited();
                return;
            }
        }

        if (target && target.closest && target.closest('.tabs') && target.classList.contains('tab')) {
            if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].indexOf(event.key) !== -1) {
                event.preventDefault();
                var tabs = Array.prototype.slice.call(document.querySelectorAll('.tabs .tab'));
                var index = tabs.indexOf(target);
                var nextIndex = index;
                if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length;
                else if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length;
                else if (event.key === 'Home') nextIndex = 0;
                else if (event.key === 'End') nextIndex = tabs.length - 1;
                var nextTab = tabs[nextIndex];
                if (nextTab) {
                    setTab(nextTab.dataset.tab);
                    nextTab.focus();
                }
                return;
            }
        }

        if (target && target.closest && target.closest('#taskList .task-item')) {
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp' || event.key === 'Home' || event.key === 'End') {
                event.preventDefault();
                var direction = event.key === 'ArrowDown' ? 'down' : event.key === 'ArrowUp' ? 'up' :
                    event.key === 'Home' ? 'home' : 'end';
                moveTaskFocus(direction);
            }
        }
    }

    function bindEvents() {
        document.addEventListener('click', handleDocumentClick);
        document.addEventListener('input', handleDocumentInput);
        document.addEventListener('change', handleDocumentChange);
        document.addEventListener('keydown', handleDocumentKeydown);
        global.addEventListener('popstate', handlePopState);

        var themeBtn = byId('themeToggle');
        if (themeBtn) themeBtn.addEventListener('click', toggleTheme);
        var newBtn = byId('newTaskBtn');
        if (newBtn) newBtn.addEventListener('click', openNewTaskModal);
        var refreshBtn = byId('refreshBtn');
        if (refreshBtn) {
            refreshBtn.addEventListener('click', function () {
                loadTasks({ force: true, silent: false });
                if (state.selectedId && state.tab === 'history') loadHistory(state.selectedId, { silent: true });
                if (state.selectedId && state.tab === 'notify') schedulePreview(0);
            });
        }
        var searchInput = byId('taskSearch');
        if (searchInput) {
            searchInput.addEventListener('input', function () {
                state.search = searchInput.value;
                var clearBtn = byId('clearSearch');
                if (clearBtn) clearBtn.hidden = !state.search;
                renderTaskList(true);
            });
        }
        var clearBtn = byId('clearSearch');
        if (clearBtn) {
            clearBtn.dataset.action = 'clear-search';
        }
        var taskList = byId('taskList');
        if (taskList) {
            taskList.addEventListener('scroll', function () {
                if (!isMobileLayout() || state.mobileView === 'list') {
                    state.listScroll = { top: taskList.scrollTop, left: taskList.scrollLeft };
                }
            }, { passive: true });
        }

        document.addEventListener('visibilitychange', function () {
            if (document.hidden) {
                if (state.dirty) flushDraftForCurrent({ silent: true, keepalive: true });
            } else {
                loadTasks({ silent: true });
                if (state.selectedId && state.tab === 'history') loadHistory(state.selectedId, { silent: true });
                if (state.selectedId && state.tab === 'notify') schedulePreview(120);
            }
        });

        global.addEventListener('beforeunload', function () {
            if (!state.dirty || !state.selectedId) return;
            var form = byId('taskForm');
            if (!form) return;
            var data = F.read(form, state.baseConfig, { ignoreName: true });
            if (blockingIssues(data.issues).length) return;
            try {
                fetch('/api/tasks/' + encodeURIComponent(state.selectedId) + '/draft', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        name: data.name || state.baseName || '未命名任务',
                        config: data.config
                    }),
                    keepalive: true
                });
            } catch (error) {
                // Ignore unload errors.
            }
        });

        if (global.matchMedia) {
            var query = global.matchMedia('(prefers-color-scheme: dark)');
            var onChange = function (event) {
                var saved = safeStorageGet(STORAGE_THEME);
                if (saved !== 'light' && saved !== 'dark') {
                    applyTheme(event.matches ? 'dark' : 'light', false);
                }
            };
            if (query.addEventListener) query.addEventListener('change', onChange);
            else if (query.addListener) query.addListener(onChange);

            var mobileQuery = global.matchMedia('(max-width: ' + MOBILE_BREAKPOINT + 'px)');
            var onMobileChange = function () {
                state.mobileView = 'list';
                state.mobileHistoryPushed = false;
                updateMobileViewUI();
                if (isMobileLayout()) restoreListScroll({ ensureSelected: false });
            };
            if (mobileQuery.addEventListener) mobileQuery.addEventListener('change', onMobileChange);
            else if (mobileQuery.addListener) mobileQuery.addListener(onMobileChange);
        } else {
            global.addEventListener('resize', function () {
                updateMobileViewUI();
            });
        }
    }

    function init() {
        applyTheme(getCurrentTheme(), false);
        normalizeMobileHistoryState();
        bindEvents();
        updateMobileViewUI();
        renderSidebar(true);
        renderDetail();
        loadTasks({ force: true, silent: true });
        state.pollTimer = setInterval(function () {
            if (document.hidden || state.applying) return;
            loadTasks({ silent: true });
        }, POLL_INTERVAL);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    global.TaskNyaTasks = {
        state: state,
        refresh: function () { return loadTasks({ force: true, silent: false }); },
        select: selectTask,
        testNotification: testNotification
    };
})(window);
