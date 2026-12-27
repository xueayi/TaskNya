(function (global) {
    'use strict';

    var ICONS = {
        plus: '<path d="M12 5v14M5 12h14"></path>',
        search: '<circle cx="11" cy="11" r="7"></circle><path d="m20 20-3.5-3.5"></path>',
        x: '<path d="M6 6l12 12M18 6 6 18"></path>',
        refresh: '<path d="M20 11a8 8 0 0 0-14.9-3M4 4v4h4"></path><path d="M4 13a8 8 0 0 0 14.9 3M20 20v-4h-4"></path>',
        sun: '<circle cx="12" cy="12" r="4"></circle><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"></path>',
        moon: '<path d="M20.5 14.5A8.5 8.5 0 0 1 9.5 3.5a8.5 8.5 0 1 0 11 11Z"></path>',
        play: '<path d="M7 4.8v14.4L19 12 7 4.8Z"></path>',
        stop: '<rect x="6" y="6" width="12" height="12" rx="2"></rect>',
        bolt: '<path d="M13 2 4 14h7l-1 8 9-12h-7l1-8Z"></path>',
        trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6"></path>',
        sliders: '<path d="M4 6h8M16 6h4M4 12h2M10 12h10M4 18h7M15 18h5"></path><circle cx="14" cy="6" r="2"></circle><circle cx="8" cy="12" r="2"></circle><circle cx="13" cy="18" r="2"></circle>',
        bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4"></path>',
        history: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"></path><path d="M3 3v5h5M12 7v5l3 2"></path>',
        alert: '<path d="M12 3 2 21h20L12 3Z"></path><path d="M12 9v5M12 17.5h.01"></path>',
        check: '<path d="m5 12 5 5L20 7"></path>',
        checkCircle: '<circle cx="12" cy="12" r="9"></circle><path d="m8 12 2.6 2.6L16 9"></path>',
        chevronDown: '<path d="m6 9 6 6 6-6"></path>',
        chevronRight: '<path d="m9 6 6 6-6 6"></path>',
        file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z"></path><path d="M14 3v5h5"></path>',
        log: '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"></path>',
        gpu: '<rect x="6" y="6" width="12" height="12" rx="2"></rect><rect x="9.5" y="9.5" width="5" height="5" rx="1"></rect><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"></path>',
        folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z"></path>',
        globe: '<circle cx="12" cy="12" r="9"></circle><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"></path>',
        broadcast: '<circle cx="12" cy="12" r="2"></circle><path d="M8.5 8.5a5 5 0 0 0 0 7M15.5 8.5a5 5 0 0 1 0 7M5.6 5.6a9 9 0 0 0 0 12.8M18.4 5.6a9 9 0 0 1 0 12.8"></path>',
        cloud: '<path d="M7 18h10a4 4 0 0 0 .6-7.95A5.5 5.5 0 0 0 7 8.5 4.5 4.5 0 0 0 7 18Z"></path>',
        server: '<rect x="3" y="4" width="18" height="7" rx="2"></rect><rect x="3" y="13" width="18" height="7" rx="2"></rect><path d="M7 7.5h.01M7 16.5h.01M11 7.5h6M11 16.5h6"></path>',
        link: '<path d="M10 13a5 5 0 0 0 7.5.5l2-2a5 5 0 0 0-7-7l-1 1"></path><path d="M14 11a5 5 0 0 0-7.5-.5l-2 2a5 5 0 0 0 7 7l1-1"></path>',
        key: '<circle cx="8" cy="15" r="4"></circle><path d="m11 12 8-8M16 7l2 2M18 5l2 2"></path>',
        eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"></path><circle cx="12" cy="12" r="3"></circle>',
        copy: '<rect x="9" y="9" width="11" height="11" rx="2"></rect><path d="M5 15V6a2 2 0 0 1 2-2h9"></path>',
        braces: '<path d="M8 4H7a2 2 0 0 0-2 2v3l-2 3 2 3v3a2 2 0 0 0 2 2h1M16 4h1a2 2 0 0 1 2 2v3l2 3-2 3v3a2 2 0 0 1-2 2h-1"></path>',
        restore: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"></path><path d="M3 3v5h5"></path>',
        external: '<path d="M14 4h6v6M20 4l-9 9"></path><path d="M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4"></path>',
        terminal: '<path d="m4 17 6-5-6-5M12 19h8"></path>',
        shield: '<path d="m12 3 8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6l8-3Z"></path><path d="m9 12 2 2 4-4"></path>',
        inbox: '<path d="M4 13h5l1 3h4l1-3h5"></path><path d="M5 5h14l1 8v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-4l1-8Z"></path>',
        info: '<circle cx="12" cy="12" r="9"></circle><path d="M12 11v5M12 7.5h.01"></path>',
        mail: '<rect x="3" y="5" width="18" height="14" rx="2"></rect><path d="m3 7 9 6 9-6"></path>',
        chat: '<path d="M21 12a8 8 0 0 1-8 8H6l-3 2 1-5a8 8 0 1 1 17-5Z"></path>',
        send: '<path d="M21 3 10 14M21 3l-7 18-4-7-7-4 18-7Z"></path>',
        wechat: '<path d="M9 16.5a6.5 6.5 0 1 1 4.8-11"></path><path d="M8 15.5 6 17l.5-2.7"></path><path d="M21 14a5 5 0 0 1-5 5h-1l-2.5 1.5.6-2.3A5 5 0 1 1 21 14Z"></path>',
        sparkles: '<path d="m12 3 1.7 4.8L18.5 9.5l-4.8 1.7L12 16l-1.7-4.8L5.5 9.5l4.8-1.7L12 3Z"></path><path d="M19 15.5 19.8 18l2.5.8-2.5.8L19 22l-.8-2.4-2.5-.8 2.5-.8.8-2.5Z"></path>',
        grid: '<rect x="4" y="4" width="7" height="7" rx="1.5"></rect><rect x="13" y="4" width="7" height="7" rx="1.5"></rect><rect x="4" y="13" width="7" height="7" rx="1.5"></rect><rect x="13" y="13" width="7" height="7" rx="1.5"></rect>',
        arrowRight: '<path d="M5 12h14M13 6l6 6-6 6"></path>',
        rotateCcw: '<path d="M4 5v5h5"></path><path d="M4.6 10a8 8 0 1 1 .9 7.2"></path>'
    };

    var STATUS_META = {
        stopped: { label: '已停止', tone: 'neutral', icon: 'stop', pulsing: false },
        initializing: { label: '初始化中', tone: 'blue', icon: 'refresh', pulsing: true },
        running: { label: '运行中', tone: 'success', icon: 'play', pulsing: true },
        rechecking: { label: '稳定性检测', tone: 'warning', icon: 'eye', pulsing: true },
        error: { label: '异常', tone: 'danger', icon: 'alert', pulsing: false },
        recovering: { label: '恢复中', tone: 'purple', icon: 'rotateCcw', pulsing: true },
        stopping: { label: '停止中', tone: 'warning', icon: 'stop', pulsing: true },
        completed: { label: '已完成', tone: 'teal', icon: 'checkCircle', pulsing: false }
    };

    var MONITOR_LABELS = {
        file: '单文件感知',
        log: '日志检查',
        gpu: 'GPU 功耗',
        directory: '多文件感知',
        http: 'HTTP 轮询',
        api: 'API 触发'
    };

    function escapeHtml(value) {
        return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, function (ch) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
        });
    }

    function escapeAttr(value) {
        return escapeHtml(value);
    }

    function isPlainObject(value) {
        return Object.prototype.toString.call(value) === '[object Object]';
    }

    function deepClone(value) {
        if (value === null || typeof value !== 'object') return value;
        if (typeof global.structuredClone === 'function') {
            try {
                return global.structuredClone(value);
            } catch (error) {
                // Fall through to JSON clone.
            }
        }
        return JSON.parse(JSON.stringify(value));
    }

    function deepMerge(base, override) {
        if (!isPlainObject(override)) return deepClone(base);
        var result = isPlainObject(base) ? deepClone(base) : {};
        Object.keys(override).forEach(function (key) {
            var next = override[key];
            if (isPlainObject(next) && isPlainObject(result[key])) {
                result[key] = deepMerge(result[key], next);
            } else {
                result[key] = deepClone(next);
            }
        });
        return result;
    }

    function getPath(object, path, fallback) {
        var current = object;
        var parts = String(path).split('.');
        for (var i = 0; i < parts.length; i += 1) {
            if (current === null || current === undefined || typeof current !== 'object') {
                return fallback;
            }
            current = current[parts[i]];
        }
        return current === undefined ? fallback : current;
    }

    function setPath(object, path, value) {
        var parts = String(path).split('.');
        var current = object;
        for (var i = 0; i < parts.length - 1; i += 1) {
            var key = parts[i];
            if (!isPlainObject(current[key])) current[key] = {};
            current = current[key];
        }
        current[parts[parts.length - 1]] = value;
        return object;
    }

    function stableStringify(value) {
        if (value === null || typeof value !== 'object') return JSON.stringify(value);
        if (Array.isArray(value)) return '[' + value.map(stableStringify).join(',') + ']';
        var keys = Object.keys(value).sort();
        return '{' + keys.map(function (key) {
            return JSON.stringify(key) + ':' + stableStringify(value[key]);
        }).join(',') + '}';
    }

    function configsEqual(a, b) {
        try {
            return stableStringify(a) === stableStringify(b);
        } catch (error) {
            return false;
        }
    }

    function isMasked(value) {
        return typeof value === 'string' && /^\*{3,}$/.test(value.trim());
    }

    function parseDateValue(value) {
        if (value === null || value === undefined || value === '') return null;
        if (value instanceof Date) return isNaN(value.getTime()) ? null : value;
        if (typeof value === 'number') {
            var ms = value < 1e12 ? value * 1000 : value;
            var fromNumber = new Date(ms);
            return isNaN(fromNumber.getTime()) ? null : fromNumber;
        }
        var text = String(value).trim();
        if (/^\d+(\.\d+)?$/.test(text)) {
            return parseDateValue(Number(text));
        }
        var parsed = new Date(text);
        return isNaN(parsed.getTime()) ? null : parsed;
    }

    function pad2(number) {
        return number < 10 ? '0' + number : String(number);
    }

    function formatDateTime(value, compact) {
        var date = parseDateValue(value);
        if (!date) return '—';
        var month = pad2(date.getMonth() + 1);
        var day = pad2(date.getDate());
        var time = pad2(date.getHours()) + ':' + pad2(date.getMinutes());
        if (compact) return month + '-' + day + ' ' + time;
        return date.getFullYear() + '-' + month + '-' + day + ' ' + time + ':' + pad2(date.getSeconds());
    }

    function formatRelativeTime(value) {
        var date = parseDateValue(value);
        if (!date) return '—';
        var diff = Date.now() - date.getTime();
        if (diff < 0) return '刚刚';
        var seconds = Math.floor(diff / 1000);
        if (seconds < 45) return '刚刚';
        var minutes = Math.floor(seconds / 60);
        if (minutes < 60) return minutes + ' 分钟前';
        var hours = Math.floor(minutes / 60);
        if (hours < 24) return hours + ' 小时前';
        var days = Math.floor(hours / 24);
        if (days < 7) return days + ' 天前';
        return formatDateTime(date, true);
    }

    function formatNumber(value) {
        if (value === null || value === undefined || value === '') return '—';
        var number = Number(value);
        if (!isFinite(number)) return String(value);
        return number.toLocaleString('zh-CN');
    }

    function statusMeta(status) {
        return STATUS_META[status] || { label: status || '未知', tone: 'neutral', icon: 'info', pulsing: false };
    }

    function icon(name, size, extraClass) {
        var content = ICONS[name] || ICONS.info;
        var dimension = size || 18;
        return '<svg class="ui-icon ' + escapeAttr(extraClass || '') + '" viewBox="0 0 24 24" width="' + dimension +
            '" height="' + dimension + '" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" ' +
            'stroke-linejoin="round" aria-hidden="true" focusable="false">' + content + '</svg>';
    }

    function toast(message, options) {
        var settings = options || {};
        var type = settings.type || 'info';
        var root = document.getElementById('toastRoot');
        if (!root) return null;
        var tone = type === 'success' ? 'success' : type === 'error' ? 'danger' : type === 'warning' ? 'warning' : 'blue';
        var iconName = type === 'success' ? 'checkCircle' : type === 'error' ? 'alert' : type === 'warning' ? 'alert' : 'info';
        var element = document.createElement('div');
        element.className = 'toast tone-' + tone;
        element.setAttribute('role', type === 'error' ? 'alert' : 'status');
        element.innerHTML =
            '<span class="toast-icon">' + icon(iconName, 18) + '</span>' +
            '<div class="toast-content">' +
            (settings.title ? '<div class="toast-title">' + escapeHtml(settings.title) + '</div>' : '') +
            '<div class="toast-message">' + escapeHtml(message || '') + '</div>' +
            '</div>' +
            '<button type="button" class="toast-close" aria-label="关闭通知">' + icon('x', 14) + '</button>';

        var timer = null;
        var duration = settings.duration === undefined ? 4200 : settings.duration;
        function remove() {
            if (!element.parentNode) return;
            if (timer) clearTimeout(timer);
            element.classList.add('is-leaving');
            setTimeout(function () {
                if (element.parentNode) element.parentNode.removeChild(element);
            }, 180);
        }
        function schedule() {
            if (duration > 0) timer = setTimeout(remove, duration);
        }
        element.querySelector('.toast-close').addEventListener('click', remove);
        element.addEventListener('mouseenter', function () {
            if (timer) clearTimeout(timer);
        });
        element.addEventListener('mouseleave', schedule);
        root.appendChild(element);
        schedule();
        return element;
    }

    var modalState = null;

    function getFocusable(container) {
        return Array.prototype.slice.call(container.querySelectorAll(
            'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )).filter(function (el) {
            return el.offsetParent !== null || el === document.activeElement;
        });
    }

    function closeModal(controller, result) {
        if (!modalState || modalState.controller !== controller) return;
        var current = modalState;
        modalState = null;
        document.removeEventListener('keydown', current.keyHandler, true);
        if (current.overlay && current.overlay.parentNode) current.overlay.parentNode.removeChild(current.overlay);
        document.body.classList.remove('modal-open');
        if (current.previousFocus && typeof current.previousFocus.focus === 'function') {
            try { current.previousFocus.focus(); } catch (error) { /* Ignore. */ }
        }
        if (typeof current.onClose === 'function') current.onClose(result);
    }

    function openModal(options) {
        var settings = options || {};
        if (modalState) closeModal(modalState.controller, false);

        var root = document.getElementById('modalRoot');
        var previousFocus = document.activeElement;
        var overlay = document.createElement('div');
        overlay.className = 'modal-overlay';
        var sizeClass = settings.size === 'lg' ? ' modal-lg' : settings.size === 'sm' ? ' modal-sm' : '';
        var tone = settings.danger ? 'danger' : (settings.tone || 'blue');
        var titleId = 'modalTitle-' + Date.now();
        overlay.innerHTML =
            '<div class="modal' + sizeClass + '" role="dialog" aria-modal="true" aria-labelledby="' + titleId + '">' +
            '<div class="modal-head">' +
            '<span class="modal-icon tone-' + tone + '">' + icon(settings.icon || (settings.danger ? 'alert' : 'info'), 20) + '</span>' +
            '<div class="modal-heading"><h2 class="modal-title" id="' + titleId + '">' + escapeHtml(settings.title || '') + '</h2>' +
            (settings.subtitle ? '<p class="modal-subtitle">' + escapeHtml(settings.subtitle) + '</p>' : '') +
            '</div>' +
            '<button type="button" class="icon-btn icon-btn-sm modal-close" aria-label="关闭对话框">' + icon('x', 16) + '</button>' +
            '</div>' +
            '<div class="modal-body"></div>' +
            '<div class="modal-error" role="alert"></div>' +
            '<div class="modal-foot">' +
            (settings.hideCancel ? '' : '<button type="button" class="btn btn-secondary modal-cancel">' + escapeHtml(settings.cancelText || '取消') + '</button>') +
            (settings.hideConfirm ? '' : '<button type="button" class="btn ' + (settings.danger ? 'btn-danger-solid' : 'btn-primary') + ' modal-confirm">' + escapeHtml(settings.confirmText || '确认') + '</button>') +
            '</div>' +
            '</div>';

        var dialog = overlay.querySelector('.modal');
        var body = overlay.querySelector('.modal-body');
        var errorBox = overlay.querySelector('.modal-error');
        var confirmBtn = overlay.querySelector('.modal-confirm');
        var cancelBtn = overlay.querySelector('.modal-cancel');
        var closeBtn = overlay.querySelector('.modal-close');
        if (typeof settings.body === 'string') {
            body.innerHTML = settings.body;
        } else if (settings.body instanceof Node) {
            body.appendChild(settings.body);
        }
        if (settings.confirmDisabled && confirmBtn) confirmBtn.disabled = true;

        var busy = false;
        var controller = {
            overlay: overlay,
            dialog: dialog,
            body: body,
            confirmBtn: confirmBtn,
            close: function (result) {
                if (busy) return;
                closeModal(controller, result === undefined ? false : result);
            },
            setBusy: function (value) {
                busy = !!value;
                if (confirmBtn) {
                    confirmBtn.disabled = busy;
                    confirmBtn.classList.toggle('is-loading', busy);
                }
                if (cancelBtn) cancelBtn.disabled = busy;
                if (closeBtn) closeBtn.disabled = busy;
            },
            setError: function (message) {
                errorBox.textContent = message || '';
                errorBox.classList.toggle('is-visible', !!message);
            },
            setConfirmDisabled: function (value) {
                if (confirmBtn) confirmBtn.disabled = !!value || busy;
            }
        };

        var keyHandler = function (event) {
            if (event.key === 'Escape') {
                event.preventDefault();
                if (!busy) controller.close(false);
                return;
            }
            if (event.key !== 'Tab') return;
            var focusable = getFocusable(dialog);
            if (!focusable.length) return;
            var first = focusable[0];
            var last = focusable[focusable.length - 1];
            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first.focus();
            }
        };
        document.addEventListener('keydown', keyHandler, true);

        overlay.addEventListener('mousedown', function (event) {
            if (event.target === overlay && !busy) controller.close(false);
        });
        if (closeBtn) closeBtn.addEventListener('click', function () { controller.close(false); });
        if (cancelBtn) cancelBtn.addEventListener('click', function () { controller.close(false); });
        if (confirmBtn) {
            confirmBtn.addEventListener('click', function () {
                if (busy) return;
                controller.setError('');
                if (typeof settings.onConfirm !== 'function') {
                    controller.close(true);
                    return;
                }
                var result;
                try {
                    result = settings.onConfirm(controller);
                } catch (error) {
                    controller.setError(error && error.message ? error.message : String(error));
                    return;
                }
                if (result && typeof result.then === 'function') {
                    controller.setBusy(true);
                    result.then(function (outcome) {
                        controller.setBusy(false);
                        if (outcome !== false) controller.close(outcome === undefined ? true : outcome);
                    }).catch(function (error) {
                        controller.setBusy(false);
                        controller.setError(error && error.message ? error.message : String(error));
                    });
                } else if (result !== false) {
                    controller.close(result === undefined ? true : result);
                }
            });
        }

        modalState = {
            controller: controller,
            overlay: overlay,
            previousFocus: previousFocus,
            keyHandler: keyHandler,
            onClose: settings.onClose
        };
        root.appendChild(overlay);
        document.body.classList.add('modal-open');
        if (typeof settings.onOpen === 'function') {
            try { settings.onOpen(controller); } catch (error) { /* Ignore. */ }
        }
        setTimeout(function () {
            var focusable = getFocusable(dialog);
            var preferred = dialog.querySelector('[autofocus]') || focusable[0];
            if (preferred) preferred.focus();
        }, 20);
        return controller;
    }

    function confirmModal(options) {
        var settings = options || {};
        return new Promise(function (resolve) {
            var resolved = false;
            function finish(value) {
                if (resolved) return;
                resolved = true;
                resolve(value);
            }
            var bodyHtml =
                '<p class="confirm-message">' + escapeHtml(settings.message || '') + '</p>' +
                (settings.details ? '<div class="confirm-details">' + escapeHtml(settings.details) + '</div>' : '');
            openModal({
                title: settings.title || '请确认',
                subtitle: settings.subtitle || '',
                icon: settings.icon || (settings.danger ? 'alert' : 'info'),
                danger: settings.danger !== false,
                tone: settings.tone,
                confirmText: settings.confirmText || '确认',
                cancelText: settings.cancelText || '取消',
                body: bodyHtml,
                onConfirm: function () {
                    finish(true);
                    return true;
                },
                onClose: function (result) {
                    if (result !== true) finish(false);
                }
            });
        });
    }

    function escapeEmphasis(text) {
        return text
            .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
            .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
    }

    function isSafeHttpUrl(url) {
        if (!/^https?:\/\/[^\s<>"'`]+$/i.test(url)) return false;
        return !/[\u0000-\u001f\u007f]/.test(url);
    }

    function parseMarkdownLinkAt(text, start) {
        var closeBracket = start + 1;
        var bracketDepth = 1;
        while (closeBracket < text.length) {
            var ch = text.charAt(closeBracket);
            if (ch === '\\' && closeBracket + 1 < text.length) {
                closeBracket += 2;
                continue;
            }
            if (ch === '[') {
                bracketDepth += 1;
            } else if (ch === ']') {
                bracketDepth -= 1;
                if (bracketDepth === 0) break;
            }
            closeBracket += 1;
        }
        if (closeBracket >= text.length || text.charAt(closeBracket + 1) !== '(') return null;
        var urlStart = closeBracket + 2;
        if (!/^https?:\/\//i.test(text.slice(urlStart, urlStart + 8))) return null;
        var depth = 1;
        var index = urlStart;
        while (index < text.length) {
            var current = text.charAt(index);
            if (current === '(') {
                depth += 1;
            } else if (current === ')') {
                depth -= 1;
                if (depth === 0) break;
            } else if (/[\s<>"'`]/.test(current)) {
                return null;
            }
            index += 1;
        }
        if (index >= text.length) return null;
        var url = text.slice(urlStart, index);
        if (!isSafeHttpUrl(url)) return null;
        var label = text.slice(start + 1, closeBracket).replace(/\\([\[\]])/g, '$1');
        return { end: index + 1, url: url, label: label };
    }

    function parseAutolinkAt(text, start) {
        if (text.charAt(start) !== '<') return null;
        if (!/^https?:\/\//i.test(text.slice(start + 1, start + 9))) return null;
        var index = start + 1;
        while (index < text.length) {
            var ch = text.charAt(index);
            if (ch === '>') {
                var url = text.slice(start + 1, index);
                if (!isSafeHttpUrl(url)) return null;
                return { end: index + 1, url: url };
            }
            if (/[\s<>"'`]/.test(ch)) return null;
            index += 1;
        }
        return null;
    }

    function linkifyInline(text, linkTokens) {
        var output = '';
        var index = 0;
        while (index < text.length) {
            var ch = text.charAt(index);
            if (ch === '[') {
                var markdownLink = parseMarkdownLinkAt(text, index);
                if (markdownLink) {
                    var labelHtml = markdownLink.label
                        ? escapeEmphasis(escapeHtml(markdownLink.label))
                        : escapeEmphasis(escapeHtml(markdownLink.url));
                    output += '\u0000LINK' + linkTokens.length + '\u0000';
                    linkTokens.push(
                        '<a href="' + escapeAttr(markdownLink.url) + '" target="_blank" rel="noopener noreferrer">' +
                        labelHtml + '</a>'
                    );
                    index = markdownLink.end;
                    continue;
                }
            } else if (ch === '<') {
                var autolink = parseAutolinkAt(text, index);
                if (autolink) {
                    output += '\u0000LINK' + linkTokens.length + '\u0000';
                    linkTokens.push(
                        '<a href="' + escapeAttr(autolink.url) + '" target="_blank" rel="noopener noreferrer">' +
                        escapeEmphasis(escapeHtml(autolink.url)) + '</a>'
                    );
                    index = autolink.end;
                    continue;
                }
            }
            output += ch;
            index += 1;
        }
        return output;
    }

    function renderMarkdown(source) {
        var text = String(source === null || source === undefined ? '' : source).replace(/\r\n?/g, '\n');
        var lines = text.split('\n');
        var html = [];
        var inCode = false;
        var codeLines = [];
        var listType = null;
        var paragraph = [];
        var inlineCodes = [];

        function inline(raw) {
            inlineCodes = [];
            var text = String(raw === null || raw === undefined ? '' : raw);
            text = text.replace(/`([^`\n]+)`/g, function (match, code) {
                var token = '\u0000CODE' + inlineCodes.length + '\u0000';
                inlineCodes.push('<code>' + escapeHtml(code) + '</code>');
                return token;
            });
            var linkTokens = [];
            text = linkifyInline(text, linkTokens);
            var escaped = escapeHtml(text);
            escaped = escapeEmphasis(escaped);
            escaped = escaped.replace(/\u0000LINK(\d+)\u0000/g, function (match, index) {
                return linkTokens[Number(index)] || '';
            });
            escaped = escaped.replace(/\u0000CODE(\d+)\u0000/g, function (match, index) {
                return inlineCodes[Number(index)] || '';
            });
            return escaped;
        }

        function flushParagraph() {
            if (!paragraph.length) return;
            html.push('<p>' + paragraph.map(inline).join('<br>') + '</p>');
            paragraph = [];
        }

        function closeList() {
            if (!listType) return;
            html.push('</' + listType + '>');
            listType = null;
        }

        lines.forEach(function (line) {
            if (/^```/.test(line.trim())) {
                if (inCode) {
                    html.push('<pre class="md-code"><code>' + escapeHtml(codeLines.join('\n')) + '</code></pre>');
                    codeLines = [];
                    inCode = false;
                } else {
                    flushParagraph();
                    closeList();
                    inCode = true;
                }
                return;
            }
            if (inCode) {
                codeLines.push(line);
                return;
            }
            if (!line.trim()) {
                flushParagraph();
                closeList();
                return;
            }
            var heading = line.match(/^(#{1,3})\s+(.*)$/);
            if (heading) {
                flushParagraph();
                closeList();
                var level = heading[1].length + 1;
                html.push('<h' + level + '>' + inline(heading[2]) + '</h' + level + '>');
                return;
            }
            if (/^(-{3,}|\*{3,})$/.test(line.trim())) {
                flushParagraph();
                closeList();
                html.push('<hr>');
                return;
            }
            var quote = line.match(/^>\s?(.*)$/);
            if (quote) {
                flushParagraph();
                closeList();
                html.push('<blockquote>' + inline(quote[1]) + '</blockquote>');
                return;
            }
            var unordered = line.match(/^\s*[-*]\s+(.*)$/);
            if (unordered) {
                flushParagraph();
                if (listType !== 'ul') {
                    closeList();
                    html.push('<ul>');
                    listType = 'ul';
                }
                html.push('<li>' + inline(unordered[1]) + '</li>');
                return;
            }
            var ordered = line.match(/^\s*\d+[.)]\s+(.*)$/);
            if (ordered) {
                flushParagraph();
                if (listType !== 'ol') {
                    closeList();
                    html.push('<ol>');
                    listType = 'ol';
                }
                html.push('<li>' + inline(ordered[1]) + '</li>');
                return;
            }
            closeList();
            paragraph.push(line);
        });
        if (inCode) {
            html.push('<pre class="md-code"><code>' + escapeHtml(codeLines.join('\n')) + '</code></pre>');
        }
        flushParagraph();
        closeList();
        return html.join('');
    }

    function copyText(text) {
        var value = String(text === null || text === undefined ? '' : text);
        if (global.navigator && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
            return navigator.clipboard.writeText(value).then(function () {
                return true;
            }).catch(function () {
                return fallbackCopy(value);
            });
        }
        return Promise.resolve(fallbackCopy(value));
    }

    function fallbackCopy(value) {
        try {
            var area = document.createElement('textarea');
            area.value = value;
            area.setAttribute('readonly', 'readonly');
            area.style.position = 'fixed';
            area.style.opacity = '0';
            document.body.appendChild(area);
            area.select();
            var ok = document.execCommand('copy');
            document.body.removeChild(area);
            return ok;
        } catch (error) {
            return false;
        }
    }

    function parseDurationSeconds(value) {
        if (value === null || value === undefined || value === '') return 0;
        if (typeof value === 'number') return isFinite(value) ? value : 0;
        var text = String(value).trim();
        if (/^\d+(\.\d+)?$/.test(text)) return Number(text);
        var total = 0;
        var matched = false;
        var pattern = /(\d+(?:\.\d+)?)\s*(d|h|m|s)/gi;
        var match;
        while ((match = pattern.exec(text)) !== null) {
            matched = true;
            var amount = Number(match[1]);
            var unit = match[2].toLowerCase();
            total += amount * (unit === 'd' ? 86400 : unit === 'h' ? 3600 : unit === 'm' ? 60 : 1);
        }
        return matched ? total : 0;
    }

    function formatDurationParts(seconds) {
        var total = Math.max(0, Math.round(Number(seconds) || 0));
        if (total > 0 && total % 3600 === 0) return { value: total / 3600, unit: 3600 };
        if (total > 0 && total % 60 === 0) return { value: total / 60, unit: 60 };
        return { value: total, unit: 1 };
    }

    global.TaskNyaUtils = {
        escapeHtml: escapeHtml,
        escapeAttr: escapeAttr,
        isPlainObject: isPlainObject,
        deepClone: deepClone,
        deepMerge: deepMerge,
        getPath: getPath,
        setPath: setPath,
        stableStringify: stableStringify,
        configsEqual: configsEqual,
        isMasked: isMasked,
        parseDateValue: parseDateValue,
        formatDateTime: formatDateTime,
        formatRelativeTime: formatRelativeTime,
        formatNumber: formatNumber,
        statusMeta: statusMeta,
        STATUS_META: STATUS_META,
        MONITOR_LABELS: MONITOR_LABELS,
        icon: icon,
        toast: toast,
        openModal: openModal,
        confirmModal: confirmModal,
        renderMarkdown: renderMarkdown,
        copyText: copyText,
        parseDurationSeconds: parseDurationSeconds,
        formatDurationParts: formatDurationParts
    };
})(window);
