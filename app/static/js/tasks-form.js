(function (global) {
    'use strict';

    var U = global.TaskNyaUtils;
    var escapeHtml = U.escapeHtml;
    var escapeAttr = U.escapeAttr;
    var icon = U.icon;

    var CONDITION_MODES = [
        { value: 'single', label: '单一条件' },
        { value: 'or', label: '任一满足' },
        { value: 'and', label: '全部满足' }
    ];

    var MONITOR_DEFS = [
        {
            key: 'file',
            configKey: 'check_file_enabled',
            label: '单文件感知',
            subtitle: '检测目标文件出现或消失',
            icon: 'file',
            tone: 'blue'
        },
        {
            key: 'log',
            configKey: 'check_log_enabled',
            label: '日志检查',
            subtitle: '匹配日志文件中的完成关键词',
            icon: 'log',
            tone: 'teal'
        },
        {
            key: 'gpu',
            configKey: 'check_gpu_power_enabled',
            label: 'GPU 功耗',
            subtitle: '功耗连续达到阈值时触发',
            icon: 'gpu',
            tone: 'purple'
        },
        {
            key: 'directory',
            configKey: 'check_directory_enabled',
            label: '多文件感知',
            subtitle: '本地目录或 WebDAV 远程目录变化',
            icon: 'folder',
            tone: 'orange'
        },
        {
            key: 'http',
            configKey: 'check_http_enabled',
            label: 'HTTP 轮询',
            subtitle: '按状态码或响应关键词判断完成',
            icon: 'globe',
            tone: 'green'
        },
        {
            key: 'api',
            configKey: 'check_api_enabled',
            label: 'API 被动触发',
            subtitle: '由外部系统调用接口触发通知',
            icon: 'broadcast',
            tone: 'indigo'
        }
    ];

    var VAR_CHIPS = [
        'project_name',
        'method',
        'detail',
        'duration',
        'start_time',
        'end_time',
        'hostname',
        'gpu_info',
        'report_summary',
        'report_change_list',
        'report_actions',
        'anime_quote'
    ];

    var INCLUDE_FIELDS = [
        { key: 'project_name', label: '项目名称' },
        { key: 'start_time', label: '开始时间' },
        { key: 'end_time', label: '结束时间' },
        { key: 'method', label: '判断方法' },
        { key: 'duration', label: '任务时长' },
        { key: 'hostname', label: '主机名' },
        { key: 'gpu_info', label: 'GPU 信息' }
    ];

    var TEST_NOTIFICATION_CHANNELS = [
        { section: 'generic_webhook', label: '通用 Webhook' },
        { section: 'webhook', label: '飞书机器人' },
        { section: 'wecom', label: '企业微信' },
        { section: 'email', label: '邮件通知' }
    ];

    var REPORT_FIELDS = [
        { key: 'summary', label: '报告摘要统计', help: '例如新增、删除、修改数量' },
        { key: 'details', label: '详细文件列表', help: '新增、删除、修改的文件明细' },
        { key: 'actions', label: '建议操作', help: '基于关键词匹配的操作建议' }
    ];

    var rowSeed = 0;

    function nextRowId(prefix) {
        rowSeed += 1;
        return prefix + '-' + rowSeed;
    }

    function fieldId(path) {
        return 'f-' + String(path).replace(/[^a-zA-Z0-9]+/g, '-');
    }

    function bool(value) {
        return value === true || value === 'true' || value === 1 || value === '1';
    }

    function arr(value) {
        return Array.isArray(value) ? value : [];
    }

    function obj(value) {
        return U.isPlainObject(value) ? value : {};
    }

    function text(value) {
        return value === null || value === undefined ? '' : String(value);
    }

    function defaultGenericBody() {
        return JSON.stringify({
            content: '[${project_name}] ${method}: ${detail}\n耗时: ${duration}\n${anime_quote}',
            message_type: 'text'
        }, null, 2);
    }

    function createDefaultConfig(name) {
        var taskName = (name && String(name).trim()) || '新监控任务';
        return {
            monitor: {
                project_name: taskName,
                check_interval: 60,
                timeout: null,
                logprint: 60,
                continuous_mode: false,
                condition_mode: 'single',

                check_file_enabled: false,
                check_file_path: '',
                check_file_detect_deletion: true,
                check_file_recheck_delay: 60,
                check_file_sample_interval: 30,

                check_log_enabled: false,
                check_log_path: '',
                check_log_markers: ['完成', 'done'],
                check_log_mode: 'full',

                check_gpu_power_enabled: false,
                check_gpu_power_threshold: 50.0,
                check_gpu_power_gpu_ids: 'all',
                check_gpu_power_consecutive_checks: 3,
                check_gpu_power_trigger_mode: 'below',

                check_directory_enabled: false,
                check_directory_source: 'path',
                check_directory_path: '',
                webdav_url: '',
                webdav_username: '',
                webdav_password: '',
                check_directory_include_folders: false,
                check_directory_exclude_keywords: [],
                check_directory_report_path: '',
                check_directory_recheck_delay: 60,
                check_directory_sample_interval: 30,
                check_directory_merge_enabled: false,
                check_directory_merge_quiet: 150,
                check_directory_merge_max_wait: 600,
                check_directory_merge_min_interval: 600,
                check_directory_group_by_folder: false,
                check_directory_fold_volumes: false,
                check_directory_fold_min: 3,
                check_directory_action_keywords: {},
                check_directory_detect_added: true,
                check_directory_detect_removed: false,
                check_directory_detect_modified: false,
                check_directory_continuous_mode: false,

                check_http_enabled: false,
                check_http_url: '',
                check_http_method: 'GET',
                check_http_headers: {},
                check_http_body: '',
                check_http_expected_status: 200,
                check_http_expected_keywords: [],
                check_http_timeout: 10,

                check_api_enabled: false,
                check_api_port: 9870,
                check_api_auth_token: ''
            },
            webhook: {
                enabled: false,
                url: '',
                title: '任务完成通知',
                color: 'green',
                footer: '此消息由 TaskNya 发送',
                custom_text_enabled: false,
                custom_text_mode: 'template',
                custom_text: '',
                include_project_name: true,
                include_project_name_title: '项目',
                include_start_time: true,
                include_start_time_title: '开始',
                include_end_time: true,
                include_end_time_title: '结束',
                include_method: true,
                include_method_title: '方式',
                include_duration: true,
                include_duration_title: '耗时',
                include_hostname: true,
                include_hostname_title: '主机',
                include_gpu_info: false,
                include_gpu_info_title: 'GPU',
                include_report_summary: true,
                include_report_details: true,
                include_report_actions: true
            },
            generic_webhook: {
                enabled: false,
                url: '',
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: defaultGenericBody(),
                retry_count: 2,
                timeout: 10,
                style: 'text',
                include_anime_quote: true,
                max_items: 10,
                report_url: '',
                include_project_name: true,
                include_project_name_title: '项目',
                include_start_time: true,
                include_start_time_title: '开始',
                include_end_time: true,
                include_end_time_title: '结束',
                include_method: true,
                include_method_title: '方式',
                include_duration: true,
                include_duration_title: '耗时',
                include_hostname: true,
                include_hostname_title: '主机',
                include_gpu_info: false,
                include_gpu_info_title: 'GPU',
                include_report_summary: true,
                include_report_details: true,
                include_report_actions: true
            },
            wecom: {
                enabled: false,
                url: '',
                title: '任务完成通知',
                footer: '此消息由 TaskNya 发送',
                msg_type: 'markdown',
                custom_text_enabled: false,
                custom_text_mode: 'template',
                custom_text: '',
                include_project_name: true,
                include_start_time: true,
                include_end_time: true,
                include_method: true,
                include_duration: true,
                include_hostname: true,
                include_gpu_info: false,
                include_report_summary: true,
                include_report_details: true,
                include_report_actions: true
            },
            email: {
                enabled: false,
                smtp_server: 'smtp.qq.com',
                smtp_port: 465,
                smtp_user: '',
                smtp_password: '',
                sender: '',
                recipient: '',
                use_ssl: true,
                title: 'TaskNya 任务完成通知',
                footer: '此邮件由 TaskNya 自动发送',
                custom_text_enabled: false,
                custom_text_mode: 'template',
                custom_text: '',
                include_project_name: true,
                include_start_time: true,
                include_end_time: true,
                include_method: true,
                include_duration: true,
                include_hostname: true,
                include_gpu_info: false,
                include_report_summary: true,
                include_report_details: true,
                include_report_actions: true
            }
        };
    }

    var PRESETS = [
        {
            id: 'blank',
            label: '通用监控',
            description: '默认关闭全部监控条件，按需自行开启与配置。',
            apply: function () { /* Keep defaults. */ }
        },
        {
            id: 'file',
            label: '单文件感知',
            description: '监控目标文件出现或删除，适合训练产出文件。',
            apply: function (config) {
                config.monitor.check_file_enabled = true;
                config.monitor.check_file_path = '/tmp/output.txt';
            }
        },
        {
            id: 'log',
            label: '日志检查',
            description: '检测日志中的完成关键词，支持全量与增量模式。',
            apply: function (config) {
                config.monitor.check_log_enabled = true;
                config.monitor.check_log_path = '/var/log/train.log';
            }
        },
        {
            id: 'gpu',
            label: 'GPU 功耗监控',
            description: 'GPU 功耗连续低于或高于阈值时触发通知。',
            apply: function (config) {
                config.monitor.check_gpu_power_enabled = true;
            }
        },
        {
            id: 'directory',
            label: '目录监控',
            description: '监控本地目录中的文件新增、删除或修改。',
            apply: function (config) {
                config.monitor.check_directory_enabled = true;
                config.monitor.check_directory_source = 'path';
                config.monitor.check_directory_path = '/data/output';
            }
        },
        {
            id: 'webdav',
            label: 'WebDAV 目录监控',
            description: '直连 WebDAV 远程根目录，监控远程文件变化。',
            apply: function (config) {
                config.monitor.check_directory_enabled = true;
                config.monitor.check_directory_source = 'webdav';
                config.monitor.check_directory_path = '/projects/output';
            }
        },
        {
            id: 'http',
            label: 'HTTP 轮询',
            description: '定期请求接口，按状态码或关键词判断完成。',
            apply: function (config) {
                config.monitor.check_http_enabled = true;
                config.monitor.check_http_url = 'https://example.com/status';
            }
        },
        {
            id: 'api',
            label: 'API 被动触发',
            description: '外部系统调用触发接口时执行通知。',
            apply: function (config) {
                config.monitor.check_api_enabled = true;
            }
        }
    ];

    function getPreset(id) {
        for (var i = 0; i < PRESETS.length; i += 1) {
            if (PRESETS[i].id === id) return PRESETS[i];
        }
        return PRESETS[0];
    }

    function createConfigFromPreset(presetId, name) {
        var config = createDefaultConfig(name);
        var preset = getPreset(presetId);
        preset.apply(config);
        return config;
    }

    function normalizeBody(value) {
        if (typeof value === 'string') return value;
        if (value && typeof value === 'object') {
            try {
                return JSON.stringify(value, null, 2);
            } catch (error) {
                return defaultGenericBody();
            }
        }
        return defaultGenericBody();
    }

    function bodyHasAnimeQuote(body) {
        if (typeof body === 'string') return body.indexOf('${anime_quote}') !== -1;
        if (body && typeof body === 'object') {
            try {
                return JSON.stringify(body).indexOf('${anime_quote}') !== -1;
            } catch (error) {
                return false;
            }
        }
        return false;
    }

    function normalizeConfig(config, name) {
        var defaults = createDefaultConfig(name);
        if (!U.isPlainObject(config)) return defaults;
        var merged = U.deepMerge(defaults, config);

        if (!U.isPlainObject(merged.monitor)) merged.monitor = defaults.monitor;
        if (!U.isPlainObject(merged.generic_webhook)) merged.generic_webhook = defaults.generic_webhook;

        if (config.generic_webhook && U.isPlainObject(config.generic_webhook)) {
            var rawGeneric = config.generic_webhook;
            if (!config.generic_webhook.style) merged.generic_webhook.style = 'custom';
            if (U.isPlainObject(config.generic_webhook.headers)) {
                merged.generic_webhook.headers = U.deepClone(config.generic_webhook.headers);
            }
            if (config.generic_webhook.body !== undefined) {
                merged.generic_webhook.body = normalizeBody(config.generic_webhook.body);
            }
            var hasExplicitQuote = Object.prototype.hasOwnProperty.call(rawGeneric, 'include_anime_quote') &&
                rawGeneric.include_anime_quote !== undefined &&
                rawGeneric.include_anime_quote !== null &&
                rawGeneric.include_anime_quote !== '';
            if (hasExplicitQuote) {
                merged.generic_webhook.include_anime_quote = bool(rawGeneric.include_anime_quote);
            } else {
                var quoteSourceBody = rawGeneric.body !== undefined && rawGeneric.body !== null
                    ? rawGeneric.body
                    : merged.generic_webhook.body;
                merged.generic_webhook.include_anime_quote = bodyHasAnimeQuote(quoteSourceBody);
            }
        }
        if (['custom', 'text', 'markdown'].indexOf(merged.generic_webhook.style) === -1) {
            merged.generic_webhook.style = 'custom';
        }
        var maxItems = parseInt(merged.generic_webhook.max_items, 10);
        merged.generic_webhook.max_items = isNaN(maxItems) ? 10 : maxItems;
        merged.generic_webhook.report_url = text(merged.generic_webhook.report_url);
        if (!U.isPlainObject(merged.generic_webhook.headers)) {
            merged.generic_webhook.headers = { 'Content-Type': 'application/json' };
        }
        merged.generic_webhook.body = normalizeBody(merged.generic_webhook.body);

        if (['single', 'or', 'and'].indexOf(merged.monitor.condition_mode) === -1) {
            merged.monitor.condition_mode = 'single';
        }
        if (['path', 'webdav'].indexOf(merged.monitor.check_directory_source) === -1) {
            merged.monitor.check_directory_source = 'path';
        }
        merged.monitor.check_directory_source = merged.monitor.check_directory_source === 'webdav' ? 'webdav' : 'path';
        var rawMonitor = config.monitor && U.isPlainObject(config.monitor) ? config.monitor : {};
        var hasContinuousMode = Object.prototype.hasOwnProperty.call(rawMonitor, 'continuous_mode');
        var hasLegacyContinuous = Object.prototype.hasOwnProperty.call(rawMonitor, 'check_directory_continuous_mode');
        if (!hasContinuousMode && hasLegacyContinuous) {
            merged.monitor.continuous_mode = bool(rawMonitor.check_directory_continuous_mode);
        } else {
            merged.monitor.continuous_mode = bool(merged.monitor.continuous_mode);
        }
        merged.monitor.check_directory_continuous_mode = merged.monitor.continuous_mode;

        if (config.monitor && U.isPlainObject(config.monitor)) {
            if (U.isPlainObject(config.monitor.check_http_headers)) {
                merged.monitor.check_http_headers = U.deepClone(config.monitor.check_http_headers);
            }
            if (U.isPlainObject(config.monitor.check_directory_action_keywords)) {
                merged.monitor.check_directory_action_keywords = U.deepClone(config.monitor.check_directory_action_keywords);
            }
        }
        if (!U.isPlainObject(merged.monitor.check_http_headers)) merged.monitor.check_http_headers = {};
        if (!U.isPlainObject(merged.monitor.check_directory_action_keywords)) {
            merged.monitor.check_directory_action_keywords = {};
        }
        if (!Array.isArray(merged.monitor.check_log_markers)) merged.monitor.check_log_markers = [];
        if (!Array.isArray(merged.monitor.check_directory_exclude_keywords)) merged.monitor.check_directory_exclude_keywords = [];
        if (!Array.isArray(merged.monitor.check_http_expected_keywords)) merged.monitor.check_http_expected_keywords = [];

        ['webhook', 'wecom', 'email'].forEach(function (section) {
            if (!U.isPlainObject(merged[section])) merged[section] = U.deepClone(defaults[section]);
            if (!merged[section].custom_text_mode) merged[section].custom_text_mode = 'template';
        });
        ['generic_webhook', 'webhook', 'wecom', 'email'].forEach(function (section) {
            var channel = merged[section];
            if (!U.isPlainObject(channel)) return;
            Object.keys(channel).forEach(function (key) {
                if (key.indexOf('include_') !== 0 || /_title$/.test(key)) return;
                if (channel[key] === undefined || channel[key] === null || channel[key] === '') {
                    channel[key] = defaults[section][key];
                } else {
                    channel[key] = bool(channel[key]);
                }
            });
        });
        if (!merged.webhook.title) merged.webhook.title = '任务完成通知';
        if (!merged.webhook.footer) merged.webhook.footer = '此消息由 TaskNya 发送';
        if (!merged.wecom.title) merged.wecom.title = '任务完成通知';
        if (!merged.wecom.footer) merged.wecom.footer = '此消息由 TaskNya 发送';
        return merged;
    }

    function getTaskSource(task) {
        var fallbackName = task && task.name ? String(task.name) : '';
        var baseName = fallbackName;
        var config = task && task.config ? normalizeConfig(task.config, baseName) : createDefaultConfig(baseName);
        if (baseName && config.monitor && !config.monitor.project_name) {
            config.monitor.project_name = baseName;
        }
        var name = baseName || config.monitor.project_name || '新监控任务';
        var appliedConfig = config;
        var hasDraft = false;
        var draft = task ? task.draft : null;
        if (draft && U.isPlainObject(draft) && Object.keys(draft).length > 0) {
            if (U.isPlainObject(draft.config) && !U.isPlainObject(draft.monitor)) {
                var wrappedName = draft.name ? String(draft.name) : name;
                var wrappedConfig = normalizeConfig(draft.config, wrappedName);
                var wrappedDiff = !U.configsEqual(wrappedConfig, appliedConfig) ||
                    (draft.name !== undefined && draft.name !== null && String(draft.name) !== baseName);
                if (wrappedDiff) {
                    config = wrappedConfig;
                    name = wrappedName;
                    hasDraft = true;
                }
            } else if (U.isPlainObject(draft.monitor)) {
                var draftConfig = normalizeConfig(draft, name);
                if (!U.configsEqual(draftConfig, appliedConfig)) {
                    config = draftConfig;
                    hasDraft = true;
                }
            }
        }
        return { name: name, config: config, hasDraft: hasDraft };
    }

    function inputValueAttrs(value, placeholder) {
        if (U.isMasked(value)) {
            return 'value="" placeholder="已保存，留空保持不变" data-masked="true" data-original="' + escapeAttr(value) + '"';
        }
        return 'value="' + escapeAttr(text(value)) + '"' + (placeholder ? ' placeholder="' + escapeAttr(placeholder) + '"' : '');
    }

    function renderTextField(options) {
        var id = options.id || fieldId(options.path);
        var spanClass = options.span ? ' span-' + options.span : '';
        var isMasked = U.isMasked(options.value);
        var input;
        if (options.secret || isMasked) {
            input = renderSecretInput({
                id: id,
                path: options.path,
                value: options.value,
                placeholder: options.placeholder,
                type: options.type || (options.secret ? 'password' : 'text')
            });
        } else {
            input = '<input class="input' + (options.mono ? ' mono' : '') + '" id="' + escapeAttr(id) + '" type="' +
                escapeAttr(options.type || 'text') + '" data-config="' + escapeAttr(options.path) + '" ' +
                inputValueAttrs(options.value, options.placeholder) + ' autocomplete="off">';
        }
        return (
            '<div class="field' + spanClass + '" data-field-for="' + escapeAttr(options.path) + '">' +
            '<div class="field-label-row"><label class="field-label" for="' + escapeAttr(id) + '">' +
            escapeHtml(options.label) +
            (isMasked && !options.secret ? '<span class="secret-badge">已保存</span>' : '') +
            '</label></div>' +
            input +
            (options.help ? '<p class="field-help">' + options.help + '</p>' : '') +
            '<p class="field-error" data-error-for="' + escapeAttr(options.path) + '"></p>' +
            '</div>'
        );
    }

    function renderFormSubsection(title, description, body) {
        return (
            '<div class="form-subsection">' +
            '<div class="form-subsection-head">' +
            '<h4>' + escapeHtml(title) + '</h4>' +
            (description ? '<p>' + escapeHtml(description) + '</p>' : '') +
            '</div>' +
            body +
            '</div>'
        );
    }

    function renderSecretInput(options) {
        var id = options.id || fieldId(options.path);
        var masked = U.isMasked(options.value);
        var type = options.type || 'password';
        if (masked) {
            return (
                '<div class="input-group secret-group">' +
                '<input class="input" id="' + escapeAttr(id) + '" type="' + escapeAttr(type) + '" data-config="' +
                escapeAttr(options.path) + '" data-masked="true" data-original="' + escapeAttr(options.value) +
                '" value="" placeholder="已保存，留空保持不变" autocomplete="new-password">' +
                '<button type="button" class="input-addon-btn" data-action="clear-secret" data-secret-target="' +
                escapeAttr(id) + '">清除</button>' +
                '</div>'
            );
        }
        return (
            '<input class="input" id="' + escapeAttr(id) + '" type="' + escapeAttr(type) + '" data-config="' +
            escapeAttr(options.path) + '" value="' + escapeAttr(text(options.value)) + '" placeholder="' +
            escapeAttr(options.placeholder || '') + '" autocomplete="new-password">'
        );
    }

    function renderSecretField(options) {
        var id = options.id || fieldId(options.path);
        var masked = U.isMasked(options.value);
        var spanClass = options.span ? ' span-' + options.span : '';
        return (
            '<div class="field' + spanClass + '" data-field-for="' + escapeAttr(options.path) + '">' +
            '<div class="field-label-row"><label class="field-label" for="' + escapeAttr(id) + '">' +
            escapeHtml(options.label) +
            (masked ? '<span class="secret-badge" data-secret-badge>已保存</span>' : '') +
            '</label></div>' +
            renderSecretInput({
                id: id,
                path: options.path,
                value: options.value,
                placeholder: options.placeholder,
                type: options.type || 'password'
            }) +
            (options.help ? '<p class="field-help">' + options.help + '</p>' : '') +
            '<p class="field-error" data-error-for="' + escapeAttr(options.path) + '"></p>' +
            '</div>'
        );
    }

    function renderNumberField(options) {
        var id = options.id || fieldId(options.path);
        var spanClass = options.span ? ' span-' + options.span : '';
        return (
            '<div class="field' + spanClass + '" data-field-for="' + escapeAttr(options.path) + '">' +
            '<div class="field-label-row"><label class="field-label" for="' + escapeAttr(id) + '">' +
            escapeHtml(options.label) + '</label></div>' +
            '<div class="input-group">' +
            '<input class="input" id="' + escapeAttr(id) + '" type="number" data-config="' +
            escapeAttr(options.path) + '" data-type="' + (options.integer ? 'int' : 'number') + '" value="' +
            escapeAttr(options.value === null || options.value === undefined ? '' : options.value) + '"' +
            (options.min !== undefined ? ' min="' + escapeAttr(options.min) + '"' : '') +
            (options.max !== undefined ? ' max="' + escapeAttr(options.max) + '"' : '') +
            ' step="' + escapeAttr(options.step || (options.integer ? '1' : 'any')) + '">' +
            (options.suffix ? '<span class="input-addon">' + escapeHtml(options.suffix) + '</span>' : '') +
            '</div>' +
            (options.help ? '<p class="field-help">' + options.help + '</p>' : '') +
            '<p class="field-error" data-error-for="' + escapeAttr(options.path) + '"></p>' +
            '</div>'
        );
    }

    function renderSelectField(options) {
        var id = options.id || fieldId(options.path);
        var spanClass = options.span ? ' span-' + options.span : '';
        var selectedValue = text(options.value);
        var optionHtml = options.options.map(function (option) {
            var value = typeof option === 'string' ? option : option.value;
            var label = typeof option === 'string' ? option : option.label;
            return '<option value="' + escapeAttr(value) + '"' + (String(value) === selectedValue ? ' selected' : '') + '>' +
                escapeHtml(label) + '</option>';
        }).join('');
        return (
            '<div class="field' + spanClass + '" data-field-for="' + escapeAttr(options.path) + '">' +
            '<div class="field-label-row"><label class="field-label" for="' + escapeAttr(id) + '">' +
            escapeHtml(options.label) + '</label></div>' +
            '<select class="select" id="' + escapeAttr(id) + '" data-config="' + escapeAttr(options.path) + '"' +
            (options.type ? ' data-type="' + escapeAttr(options.type) + '"' : '') + '>' +
            optionHtml + '</select>' +
            (options.help ? '<p class="field-help">' + options.help + '</p>' : '') +
            '<p class="field-error" data-error-for="' + escapeAttr(options.path) + '"></p>' +
            '</div>'
        );
    }

    function renderSwitchField(options) {
        var id = options.id || fieldId(options.path);
        var spanClass = options.span ? ' span-' + options.span : '';
        var checked = bool(options.checked);
        return (
            '<div class="field switch-field' + spanClass + '" data-field-for="' + escapeAttr(options.path) + '">' +
            '<label class="switch-row" for="' + escapeAttr(id) + '">' +
            '<span class="switch">' +
            '<input id="' + escapeAttr(id) + '" type="checkbox" data-config="' + escapeAttr(options.path) + '"' +
            (options.monitorKey ? ' data-monitor="' + escapeAttr(options.monitorKey) + '"' : '') +
            (options.channelKey ? ' data-channel="' + escapeAttr(options.channelKey) + '"' : '') +
            (options.nullToggle ? ' data-null-toggle="' + escapeAttr(options.nullToggle) + '"' : '') +
            (options.customToggle ? ' data-custom-toggle="' + escapeAttr(options.customToggle) + '"' : '') +
            (checked ? ' checked' : '') + '>' +
            '<span class="switch-track"></span>' +
            '</span>' +
            '<span class="switch-copy"><span class="switch-label">' + escapeHtml(options.label) + '</span>' +
            (options.help ? '<span class="field-help">' + options.help + '</span>' : '') +
            '</span>' +
            '</label>' +
            '</div>'
        );
    }

    function renderDurationField(options) {
        var path = options.path;
        var id = options.id || fieldId(path);
        var nullable = !!options.nullable;
        var rawValue = options.value;
        var isNull = nullable && (rawValue === null || rawValue === undefined || rawValue === '' || rawValue === 0);
        var total = U.parseDurationSeconds(rawValue);
        var parts = U.formatDurationParts(total);
        var spanClass = options.span ? ' span-' + options.span : '';
        return (
            '<div class="field duration-field' + (isNull ? ' is-null' : '') + spanClass + '" data-duration-field="' +
            escapeAttr(path) + '">' +
            '<div class="field-label-row">' +
            '<label class="field-label" for="' + escapeAttr(id) + '">' + escapeHtml(options.label) + '</label>' +
            (nullable
                ? '<label class="inline-check"><input type="checkbox" data-null-toggle="' + escapeAttr(path) + '"' +
                (isNull ? ' checked' : '') + '><span>不限时长</span></label>'
                : '') +
            '</div>' +
            '<div class="input-group duration-control">' +
            '<input class="input" id="' + escapeAttr(id) + '" type="number" min="0" step="1" data-seconds-value="' +
            escapeAttr(path) + '"' + (nullable ? ' data-nullable="true"' : '') + ' value="' + escapeAttr(parts.value) +
            '"' + (isNull ? ' disabled' : '') + '>' +
            '<select class="select unit-select" data-seconds-unit="' + escapeAttr(path) + '" aria-label="' +
            escapeAttr(options.label) + '单位"' + (isNull ? ' disabled' : '') + '>' +
            '<option value="1"' + (parts.unit === 1 ? ' selected' : '') + '>秒</option>' +
            '<option value="60"' + (parts.unit === 60 ? ' selected' : '') + '>分钟</option>' +
            '<option value="3600"' + (parts.unit === 3600 ? ' selected' : '') + '>小时</option>' +
            '</select>' +
            '</div>' +
            (options.help ? '<p class="field-help">' + options.help + '</p>' : '') +
            '<p class="field-error" data-error-for="' + escapeAttr(path) + '"></p>' +
            '</div>'
        );
    }

    function renderTagChips(values) {
        return arr(values).filter(function (value) {
            return text(value).trim() !== '';
        }).map(function (value) {
            var label = text(value);
            return (
                '<span class="tag-chip" data-chip-value="' + escapeAttr(label) + '">' +
                '<span>' + escapeHtml(label) + '</span>' +
                '<button type="button" data-action="remove-chip" aria-label="移除 ' + escapeAttr(label) + '">' +
                icon('x', 12) + '</button>' +
                '</span>'
            );
        }).join('');
    }

    function renderTagEditor(options) {
        var spanClass = options.span ? ' span-' + options.span : '';
        var id = fieldId(options.path);
        return (
            '<div class="field' + spanClass + '" data-field-for="' + escapeAttr(options.path) + '">' +
            '<div class="field-label-row"><span class="field-label" id="' + escapeAttr(id) + '-label">' +
            escapeHtml(options.label) + '</span></div>' +
            '<div class="tag-editor" data-tags="' + escapeAttr(options.path) + '">' +
            '<div class="tag-chips">' + renderTagChips(options.values) +
            '<input type="text" class="tag-entry" placeholder="' + escapeAttr(options.placeholder || '输入后按回车添加') +
            '" aria-labelledby="' + escapeAttr(id) + '-label">' +
            '</div>' +
            '<button type="button" class="btn btn-ghost btn-sm tag-add-btn" data-action="add-chip">' +
            icon('plus', 13) + ' 添加</button>' +
            '</div>' +
            (options.help ? '<p class="field-help">' + options.help + '</p>' : '') +
            '<p class="field-error" data-error-for="' + escapeAttr(options.path) + '"></p>' +
            '</div>'
        );
    }

    function renderActionRuleRow(action, keywords) {
        var keywordsText = Array.isArray(keywords) ? keywords.join(', ') : text(keywords);
        return (
            '<div class="rule-row" data-action-rule-row>' +
            '<input class="input" type="text" data-rule-action value="' + escapeAttr(text(action)) +
            '" placeholder="建议内容，例如：准备压制视频" aria-label="建议内容">' +
            '<input class="input" type="text" data-rule-keywords value="' + escapeAttr(keywordsText) +
            '" placeholder="触发关键词，逗号分隔" aria-label="触发关键词">' +
            '<button type="button" class="icon-btn icon-btn-sm rule-remove" data-action="remove-action-rule" aria-label="删除规则">' +
            icon('x', 15) + '</button>' +
            '</div>'
        );
    }

    function renderActionRules(rules) {
        var entries = Object.keys(obj(rules)).map(function (key) {
            return renderActionRuleRow(key, rules[key]);
        }).join('');
        return (
            '<div class="field span-full" data-field-for="monitor.check_directory_action_keywords">' +
            '<div class="field-label-row"><span class="field-label">操作建议规则</span></div>' +
            '<div class="rules-editor" data-action-rules>' + entries + '</div>' +
            '<button type="button" class="btn btn-ghost btn-sm" data-action="add-action-rule">' +
            icon('plus', 13) + ' 添加规则</button>' +
            '<p class="field-help">左侧为建议内容，右侧为触发关键词（逗号分隔）；文件命中关键词时会在通知中附带建议。</p>' +
            '</div>'
        );
    }

    function renderHeaderRow(key, value, masked) {
        var isMasked = masked || U.isMasked(value);
        var valueInput = isMasked
            ? '<input class="input mono" type="text" data-header-value data-masked="true" data-original="' +
              escapeAttr(value) + '" value="" placeholder="***（保持不变）" aria-label="请求头的值">'
            : '<input class="input mono" type="text" data-header-value value="' + escapeAttr(text(value)) +
              '" placeholder="值" aria-label="请求头的值">';
        return (
            '<div class="kv-row" data-header-row>' +
            '<input class="input mono" type="text" data-header-key value="' + escapeAttr(text(key)) +
            '" placeholder="名称，例如 Authorization" aria-label="请求头名称">' +
            valueInput +
            '<button type="button" class="icon-btn icon-btn-sm rule-remove" data-action="remove-header" aria-label="删除请求头">' +
            icon('x', 15) + '</button>' +
            '</div>'
        );
    }

    function renderHeadersEditor(path, headers) {
        var entries = Object.keys(obj(headers));
        var rows = entries.map(function (key) {
            return renderHeaderRow(key, headers[key], U.isMasked(headers[key]));
        }).join('');
        if (!entries.length) rows = renderHeaderRow('', '', false);
        var rawId = fieldId(path) + '-raw';
        var pretty = '';
        try {
            pretty = JSON.stringify(obj(headers), null, 2);
        } catch (error) {
            pretty = '{}';
        }
        return (
            '<div class="headers-editor" data-headers-editor="' + escapeAttr(path) + '" data-mode="fields">' +
            '<div class="editor-head">' +
            '<div><span class="field-label">请求头</span>' +
            '<p class="field-help">用于鉴权或指定内容类型；已保存的敏感值会以 *** 保留。</p></div>' +
            '<div class="segmented small" role="group" aria-label="请求头编辑模式">' +
            '<button type="button" class="seg-btn" data-action="headers-mode" data-mode="fields" aria-pressed="true">键值对</button>' +
            '<button type="button" class="seg-btn" data-action="headers-mode" data-mode="raw" aria-pressed="false">原始 JSON</button>' +
            '</div>' +
            '</div>' +
            '<div data-headers-fields>' +
            '<div class="kv-list" data-headers-rows>' + rows + '</div>' +
            '<button type="button" class="btn btn-ghost btn-sm" data-action="add-header">' +
            icon('plus', 13) + ' 添加请求头</button>' +
            '</div>' +
            '<div data-headers-raw-panel hidden>' +
            '<textarea class="textarea mono code-textarea" id="' + escapeAttr(rawId) +
            '" data-headers-raw rows="5" spellcheck="false" ' +
            'placeholder=\'{"Content-Type": "application/json"}\'>' + escapeHtml(pretty) + '</textarea>' +
            '</div>' +
            '<p class="field-error" data-error-for="' + escapeAttr(path) + '"></p>' +
            '</div>'
        );
    }

    function renderJsonField(options) {
        var id = options.id || fieldId(options.path);
        var spanClass = options.span ? ' span-' + options.span : '';
        var actions = options.actions || '';
        var vars = options.vars || '';
        return (
            '<div class="field' + spanClass + '" data-field-for="' + escapeAttr(options.path) + '">' +
            '<div class="field-label-row">' +
            '<label class="field-label" for="' + escapeAttr(id) + '">' + escapeHtml(options.label) + '</label>' +
            (actions ? '<div class="field-actions">' + actions + '</div>' : '') +
            '</div>' +
            '<textarea class="textarea mono code-textarea" id="' + escapeAttr(id) + '" data-json-field="' +
            escapeAttr(options.path) + '" rows="' + (options.rows || 6) + '" spellcheck="false" placeholder="' +
            escapeAttr(options.placeholder || '') + '">' + escapeHtml(text(options.value)) + '</textarea>' +
            '<div class="json-status" data-json-status="' + escapeAttr(options.path) + '"></div>' +
            (options.help ? '<p class="field-help">' + options.help + '</p>' : '') +
            '<p class="field-error" data-error-for="' + escapeAttr(options.path) + '"></p>' +
            vars +
            '</div>'
        );
    }

    function renderVarChips(targetId) {
        return (
            '<div class="var-chips" aria-label="插入变量">' +
            VAR_CHIPS.map(function (name) {
                return '<button type="button" class="var-chip" data-action="insert-var" data-var="${' + escapeAttr(name) +
                    '}" data-insert-target="' + escapeAttr(targetId) + '" title="插入 ${' + escapeAttr(name) + '}">${' +
                    escapeHtml(name) + '}</button>';
            }).join('') +
            '</div>'
        );
    }

    function renderSegmentedRadio(options) {
        return (
            '<div class="segmented' + (options.className ? ' ' + escapeAttr(options.className) : '') +
            '" role="radiogroup" aria-label="' + escapeAttr(options.label || '') + '">' +
            options.options.map(function (option) {
                return (
                    '<label class="seg-option">' +
                    '<input type="radio" name="' + escapeAttr(options.name) + '" value="' + escapeAttr(option.value) +
                    '" data-config="' + escapeAttr(options.path) + '"' +
                    (options.extraAttr || '') +
                    (String(options.value) === String(option.value) ? ' checked' : '') + '>' +
                    '<span>' + escapeHtml(option.label) +
                    (option.hint ? '<small>' + escapeHtml(option.hint) + '</small>' : '') +
                    '</span>' +
                    '</label>'
                );
            }).join('') +
            '</div>'
        );
    }

    function renderConfig(container, config, options) {
        var settings = options || {};
        var openCards = settings.openCards || moduleState.openCards || {};
        moduleState.openCards = openCards;
        var monitor = config.monitor;
        var taskName = settings.taskName || monitor.project_name || '';
        var conditionRadios = renderSegmentedRadio({
            name: 'condition_mode',
            path: 'monitor.condition_mode',
            value: monitor.condition_mode || 'single',
            label: '条件组合模式',
            options: CONDITION_MODES
        });

        var html =
            '<div class="panel-stack">' +
            '<div class="section-heading">' +
            '<div><h2>基础与组合条件</h2><p>设置任务节奏与完成判定逻辑</p></div>' +
            '<span class="section-chip">草稿自动保存</span>' +
            '</div>' +
            '<section class="card form-card">' +
            '<div class="form-grid cols-2">' +
            '<div class="field" data-field-for="task_name">' +
            '<div class="field-label-row"><label class="field-label" for="taskNameInput">任务名称</label></div>' +
            '<input class="input" id="taskNameInput" type="text" value="' + escapeAttr(taskName) +
            '" placeholder="例如：训练任务完成监控" maxlength="120" autocomplete="off">' +
            '<p class="field-error" data-error-for="task_name"></p>' +
            '</div>' +
            renderTextField({
                path: 'monitor.project_name',
                label: '通知中的项目名称',
                value: monitor.project_name,
                placeholder: '出现在通知消息中的项目名',
                help: '用于通知内容中的 ${project_name} 变量。'
            }) +
            '</div>' +
            '<div class="form-grid cols-3" style="margin-top:14px">' +
            renderDurationField({
                path: 'monitor.check_interval',
                label: '检查间隔',
                value: monitor.check_interval,
                help: '每隔多久执行一次检测。'
            }) +
            renderDurationField({
                path: 'monitor.logprint',
                label: '日志打印间隔',
                value: monitor.logprint,
                help: '运行日志的输出周期。'
            }) +
            renderDurationField({
                path: 'monitor.timeout',
                label: '监控持续时间',
                value: monitor.timeout,
                nullable: true,
                help: '达到时长后自动结束；勾选不限则持续运行。'
            }) +
            '</div>' +
            '<div class="form-grid cols-2" style="margin-top:14px">' +
            renderSwitchField({
                path: 'monitor.continuous_mode',
                label: '持续监控模式',
                checked: monitor.continuous_mode,
                help: '触发通知后继续运行，持续捕获后续变化。'
            }) +
            '<div class="field switch-field">' +
            '<div class="callout compact">' +
            '<span class="callout-icon">' + icon('info', 16) + '</span>' +
            '<div>组合条件用于决定多个监控同时启用时的触发方式；可在下方随时调整。</div>' +
            '</div>' +
            '</div>' +
            '</div>' +
            '<div class="condition-builder" id="conditionBuilder">' +
            '<div class="condition-builder-head">' +
            '<div><span class="field-label">可视化组合条件</span>' +
            '<p class="field-help">启用多个监控后，在这里选择触发逻辑。</p></div>' +
            conditionRadios +
            '</div>' +
            '<div class="condition-flow" id="conditionFlow"></div>' +
            '<p class="condition-hint" id="conditionHint"></p>' +
            '</div>' +
            '</section>' +

            '<div class="section-heading">' +
            '<div><h2>监控条件</h2><p>启用需要的检测方式，开启后会加入上方组合条件</p></div>' +
            '</div>' +
            MONITOR_DEFS.map(function (def) {
                return renderMonitorCard(def, config, openCards);
            }).join('') +
            '</div>';

        container.innerHTML = html;
    }

    function renderMonitorCard(def, config, openCards) {
        var monitor = config.monitor;
        var enabled = bool(monitor[def.configKey]);
        var bodyId = 'monitor-body-' + def.key;
        var hasStoredOpen = Object.prototype.hasOwnProperty.call(openCards, bodyId);
        var open = hasStoredOpen ? !!openCards[bodyId] : enabled;
        return (
            '<section class="card config-card monitor-card' + (enabled ? ' is-enabled' : '') +
            (open ? '' : ' collapsed') + '" data-monitor-card="' + escapeAttr(def.key) + '">' +
            '<div class="config-card-head">' +
            '<div class="config-card-title">' +
            '<span class="icon-tile tone-' + def.tone + '">' + icon(def.icon, 19) + '</span>' +
            '<div><h3>' + escapeHtml(def.label) + '</h3><p>' + escapeHtml(def.subtitle) + '</p></div>' +
            '</div>' +
            '<div class="config-card-controls">' +
            '<label class="switch" title="启用' + escapeAttr(def.label) + '">' +
            '<input type="checkbox" data-config="monitor.' + escapeAttr(def.configKey) + '" data-monitor="' +
            escapeAttr(def.key) + '"' + (enabled ? ' checked' : '') + ' aria-label="启用' + escapeAttr(def.label) + '">' +
            '<span class="switch-track"></span>' +
            '</label>' +
            '<button type="button" class="icon-btn icon-btn-sm card-toggle" data-action="toggle-card" data-toggle-card="' + escapeAttr(bodyId) +
            '" aria-expanded="' + (open ? 'true' : 'false') + '" aria-controls="' + escapeAttr(bodyId) +
            '" aria-label="展开或收起' + escapeAttr(def.label) + '">' + icon('chevronDown', 16) + '</button>' +
            '</div>' +
            '</div>' +
            '<div class="config-card-body" id="' + escapeAttr(bodyId) + '"' + (open ? '' : ' hidden') + '>' +
            renderMonitorBody(def, monitor) +
            '</div>' +
            '</section>'
        );
    }

    function renderMonitorBody(def, monitor) {
        if (def.key === 'file') {
            return (
                '<div class="form-grid cols-2">' +
                renderTextField({
                    path: 'monitor.check_file_path',
                    label: '检查文件路径',
                    value: monitor.check_file_path,
                    placeholder: '/data/output/model.pth',
                    help: '支持绝对路径或相对路径；文件出现或消失时触发。',
                    span: 2
                }) +
                '</div>' +
                renderFormSubsection(
                    '文件稳定性检测',
                    '发现变化后持续观察，文件在稳定时长内不再变化才确认触发。',
                    '<div class="form-grid cols-2">' +
                    renderNumberField({
                        path: 'monitor.check_file_recheck_delay',
                        label: '稳定时长',
                        value: monitor.check_file_recheck_delay,
                        min: 0,
                        step: 'any',
                        suffix: '秒',
                        help: '文件连续稳定达到该时长后才确认触发；0 表示不等待。'
                    }) +
                    '<div data-show-when-window="monitor.check_file_recheck_delay">' +
                    renderNumberField({
                        path: 'monitor.check_file_sample_interval',
                        label: '采样间隔',
                        value: monitor.check_file_sample_interval,
                        min: 0,
                        step: 'any',
                        suffix: '秒',
                        help: '稳定性检测期间重复采样的间隔，实际间隔不超过稳定时长。'
                    }) +
                    '</div>' +
                    '</div>'
                ) +
                '<div class="switch-grid" style="margin-top:14px">' +
                renderSwitchField({
                    path: 'monitor.check_file_detect_deletion',
                    label: '检测文件删除',
                    checked: monitor.check_file_detect_deletion,
                    help: '文件从存在变为不存在时触发通知。'
                }) +
                '</div>'
            );
        }
        if (def.key === 'log') {
            return (
                '<div class="form-grid cols-2">' +
                renderTextField({
                    path: 'monitor.check_log_path',
                    label: '日志文件路径',
                    value: monitor.check_log_path,
                    placeholder: '/var/log/train.log',
                    span: 2
                }) +
                renderSelectField({
                    path: 'monitor.check_log_mode',
                    label: '检测模式',
                    value: monitor.check_log_mode || 'full',
                    options: [
                        { value: 'full', label: '全量检测：每次检查整个文件' },
                        { value: 'incremental', label: '增量检测：只检查新增内容' }
                    ],
                    help: '增量模式适合持续追加的日志文件。'
                }) +
                renderTagEditor({
                    path: 'monitor.check_log_markers',
                    label: '触发关键词',
                    values: monitor.check_log_markers,
                    placeholder: '输入关键词后按回车',
                    help: '日志中出现任一关键词时，认为任务已完成。'
                }) +
                '</div>'
            );
        }
        if (def.key === 'gpu') {
            return (
                '<div class="form-grid cols-4">' +
                renderSelectField({
                    path: 'monitor.check_gpu_power_trigger_mode',
                    label: '触发模式',
                    value: monitor.check_gpu_power_trigger_mode || 'below',
                    options: [
                        { value: 'below', label: '低于阈值触发' },
                        { value: 'above', label: '高于阈值触发' }
                    ]
                }) +
                renderNumberField({
                    path: 'monitor.check_gpu_power_threshold',
                    label: '功耗阈值',
                    value: monitor.check_gpu_power_threshold,
                    min: 0,
                    step: '0.1',
                    suffix: 'W',
                    help: '需要本机可执行 nvidia-smi。'
                }) +
                renderTextField({
                    path: 'monitor.check_gpu_power_gpu_ids',
                    label: 'GPU ID',
                    value: monitor.check_gpu_power_gpu_ids,
                    placeholder: 'all 或 0,1',
                    help: 'all 表示全部 GPU。'
                }) +
                renderNumberField({
                    path: 'monitor.check_gpu_power_consecutive_checks',
                    label: '连续检测次数',
                    value: monitor.check_gpu_power_consecutive_checks,
                    min: 1,
                    step: 1,
                    integer: true,
                    suffix: '次',
                    help: '连续达到阈值后触发。'
                }) +
                '</div>'
            );
        }
        if (def.key === 'directory') {
            var source = monitor.check_directory_source === 'webdav' ? 'webdav' : 'path';
            return (
                '<div class="directory-source-row">' +
                '<div><span class="field-label">目录来源</span>' +
                '<p class="field-help">本地路径或直连 WebDAV 远程目录。</p></div>' +
                renderSegmentedRadio({
                    name: 'directory_source',
                    path: 'monitor.check_directory_source',
                    value: source,
                    label: '目录来源',
                    options: [
                        { value: 'path', label: '本地路径' },
                        { value: 'webdav', label: 'WebDAV 直连' }
                    ],
                    extraAttr: ' data-source-radio'
                }) +
                '</div>' +
                '<div class="source-panel" data-source-panel="webdav"' + (source === 'webdav' ? '' : ' hidden') + '>' +
                '<div class="form-grid cols-2">' +
                renderTextField({
                    path: 'monitor.webdav_url',
                    label: 'WebDAV 地址',
                    value: monitor.webdav_url,
                    placeholder: 'https://dav.example.com/remote.php/dav/files/user',
                    help: '直连 WebDAV 读取目录，无需本地同步。',
                    span: 2
                }) +
                renderTextField({
                    path: 'monitor.webdav_username',
                    label: 'WebDAV 用户名',
                    value: monitor.webdav_username,
                    placeholder: '用户名'
                }) +
                renderSecretField({
                    path: 'monitor.webdav_password',
                    label: 'WebDAV 密码',
                    value: monitor.webdav_password,
                    placeholder: '输入密码',
                    type: 'password',
                    help: '已保存的密码以 *** 返回，留空保持不变。'
                }) +
                '</div>' +
                '</div>' +
                '<div class="form-grid cols-2" style="margin-top:14px">' +
                '<div class="field span-2" data-field-for="monitor.check_directory_path">' +
                '<div class="field-label-row"><label class="field-label" for="f-monitor-check-directory-path" data-path-label>' +
                (source === 'webdav' ? '远程目录（相对 WebDAV 根）' : '监控目录路径') + '</label></div>' +
                '<input class="input" id="f-monitor-check-directory-path" type="text" data-config="monitor.check_directory_path" ' +
                'data-path-input value="' + escapeAttr(text(monitor.check_directory_path)) + '" placeholder="' +
                (source === 'webdav' ? '/projects/output' : '/data/output 或 D:\\outputs') + '">' +
                '<p class="field-help" data-path-help>' +
                (source === 'webdav'
                    ? '填写相对 WebDAV 根目录的路径，例如 <code>/team/output</code>。'
                    : '本地绝对路径或相对路径，例如 <code>/data/output</code> 或 <code>D:\\outputs</code>。') +
                '</p>' +
                '<p class="field-error" data-error-for="monitor.check_directory_path"></p>' +
                '</div>' +
                '</div>' +
                '<div class="switch-grid" style="margin-top:14px">' +
                renderSwitchField({
                    path: 'monitor.check_directory_detect_added',
                    label: '检测文件新增',
                    checked: monitor.check_directory_detect_added
                }) +
                renderSwitchField({
                    path: 'monitor.check_directory_detect_removed',
                    label: '检测文件删除',
                    checked: monitor.check_directory_detect_removed
                }) +
                renderSwitchField({
                    path: 'monitor.check_directory_detect_modified',
                    label: '检测文件修改',
                    checked: monitor.check_directory_detect_modified
                }) +
                renderSwitchField({
                    path: 'monitor.check_directory_include_folders',
                    label: '检测文件夹变化',
                    checked: monitor.check_directory_include_folders
                }) +
                '</div>' +
                '<div class="callout compact" style="margin-top:12px">' +
                '<span class="callout-icon">' + icon('info', 16) + '</span>' +
                '<div>目录触发后是否继续运行由上方“持续监控模式”统一控制。</div>' +
                '</div>' +
                renderFormSubsection(
                    '文件稳定性检测',
                    '目录中的变化持续观察稳定后才确认触发；采样间隔实际不会超过稳定时长。',
                    '<div class="form-grid cols-2">' +
                    renderNumberField({
                        path: 'monitor.check_directory_recheck_delay',
                        label: '稳定时长',
                        value: monitor.check_directory_recheck_delay,
                        min: 0,
                        step: 'any',
                        suffix: '秒',
                        help: '文件连续稳定达到该时长后才确认触发；0 表示不等待。'
                    }) +
                    '<div data-show-when-window="monitor.check_directory_recheck_delay">' +
                    renderNumberField({
                        path: 'monitor.check_directory_sample_interval',
                        label: '采样间隔',
                        value: monitor.check_directory_sample_interval,
                        min: 0,
                        step: 'any',
                        suffix: '秒',
                        help: '稳定性检测期间重复采样的间隔，实际间隔不超过稳定时长。'
                    }) +
                    '</div>' +
                    '</div>'
                ) +
                renderFormSubsection(
                    '智能合并',
                    '短时间内的多次稳定性检测通过可合并为一条通知，整批真实明细和计数完整保留。',
                    '<div class="switch-grid">' +
                    renderSwitchField({
                        path: 'monitor.check_directory_merge_enabled',
                        label: '启用智能合并',
                        checked: monitor.check_directory_merge_enabled,
                        help: '关闭时每次稳定性检测通过即单独推送。'
                    }) +
                    '</div>' +
                    '<div data-show-when-checked="monitor.check_directory_merge_enabled" style="margin-top:12px">' +
                    '<div class="form-grid cols-3">' +
                    renderNumberField({
                        path: 'monitor.check_directory_merge_quiet',
                        label: '静默时长',
                        value: monitor.check_directory_merge_quiet,
                        min: 0,
                        step: 'any',
                        suffix: '秒',
                        help: '最后一次变化后，持续无新变化达到该时长才合并推送；不能大于最长等待。'
                    }) +
                    renderNumberField({
                        path: 'monitor.check_directory_merge_max_wait',
                        label: '最长等待',
                        value: monitor.check_directory_merge_max_wait,
                        min: 0,
                        step: 'any',
                        suffix: '秒',
                        help: '从首次待推送变化起最多等待多久，到时立即合并推送；需大于 0。'
                    }) +
                    renderNumberField({
                        path: 'monitor.check_directory_merge_min_interval',
                        label: '推送最小间隔',
                        value: monitor.check_directory_merge_min_interval,
                        min: 0,
                        step: 'any',
                        suffix: '秒',
                        help: '相邻两次合并推送的最小间隔；不能大于最长等待。'
                    }) +
                    '</div>' +
                    '</div>'
                ) +
                renderFormSubsection(
                    '报告整理',
                    '分组与折叠只调整明细展示方式，不省略整批真实文件明细和计数。',
                    '<div class="switch-grid">' +
                    renderSwitchField({
                        path: 'monitor.check_directory_group_by_folder',
                        label: '分目录分组',
                        checked: monitor.check_directory_group_by_folder,
                        help: '按文件所在目录分组展示明细。'
                    }) +
                    renderSwitchField({
                        path: 'monitor.check_directory_fold_volumes',
                        label: '分卷折叠',
                        checked: monitor.check_directory_fold_volumes,
                        help: '同一卷内文件达到最低数量时折叠展示。'
                    }) +
                    '</div>' +
                    '<div data-show-when-checked="monitor.check_directory_fold_volumes" style="margin-top:12px">' +
                    '<div class="form-grid cols-2">' +
                    renderNumberField({
                        path: 'monitor.check_directory_fold_min',
                        label: '分卷折叠最低数量',
                        value: monitor.check_directory_fold_min,
                        min: 2,
                        step: 1,
                        integer: true,
                        suffix: '个',
                        help: '每个卷至少包含多少个文件时才折叠；需为不小于 2 的整数。'
                    }) +
                    '</div>' +
                    '</div>'
                ) +
                '<div class="form-grid cols-2" style="margin-top:14px">' +
                renderTextField({
                    path: 'monitor.check_directory_report_path',
                    label: '报告保存路径',
                    value: monitor.check_directory_report_path,
                    placeholder: '留空则保存到监控目录'
                }) +
                renderTagEditor({
                    path: 'monitor.check_directory_exclude_keywords',
                    label: '排除关键词',
                    values: monitor.check_directory_exclude_keywords,
                    placeholder: '输入关键词后按回车',
                    help: '路径中包含这些关键词时将被忽略。',
                    span: 2
                }) +
                renderActionRules(monitor.check_directory_action_keywords) +
                '</div>'
            );
        }
        if (def.key === 'http') {
            var headersPretty = '{}';
            try {
                headersPretty = JSON.stringify(obj(monitor.check_http_headers), null, 2);
            } catch (error) {
                headersPretty = '{}';
            }
            return (
                '<div class="form-grid cols-2">' +
                renderTextField({
                    path: 'monitor.check_http_url',
                    label: '请求 URL',
                    value: monitor.check_http_url,
                    placeholder: 'https://api.example.com/status',
                    span: 2
                }) +
                renderSelectField({
                    path: 'monitor.check_http_method',
                    label: 'HTTP 方法',
                    value: monitor.check_http_method || 'GET',
                    options: ['GET', 'POST', 'PUT', 'PATCH', 'DELETE']
                }) +
                '<div class="form-grid cols-2">' +
                renderNumberField({
                    path: 'monitor.check_http_expected_status',
                    label: '期望状态码',
                    value: monitor.check_http_expected_status,
                    min: 100,
                    max: 599,
                    step: 1,
                    integer: true
                }) +
                renderNumberField({
                    path: 'monitor.check_http_timeout',
                    label: '请求超时',
                    value: monitor.check_http_timeout,
                    min: 1,
                    step: 1,
                    integer: true,
                    suffix: '秒'
                }) +
                '</div>' +
                renderJsonField({
                    path: 'monitor.check_http_headers',
                    label: '请求头（JSON 对象）',
                    value: headersPretty,
                    rows: 4,
                    placeholder: '{"Authorization": "Bearer ..."}',
                    actions: '<button type="button" class="btn btn-ghost btn-xs" data-action="format-json" data-target="' +
                        fieldId('monitor.check_http_headers') + '">' + icon('braces', 13) + ' 格式化</button>',
                    span: 2
                }) +
                renderTagEditor({
                    path: 'monitor.check_http_expected_keywords',
                    label: '期望关键词',
                    values: monitor.check_http_expected_keywords,
                    placeholder: '输入关键词后按回车',
                    help: '响应体包含任一关键词时触发；留空则仅检查状态码。',
                    span: 2
                }) +
                '<div class="field span-2" data-field-for="monitor.check_http_body">' +
                '<div class="field-label-row"><label class="field-label" for="f-monitor-check-http-body">请求体</label></div>' +
                '<textarea class="textarea mono code-textarea" id="f-monitor-check-http-body" data-config="monitor.check_http_body" rows="3" ' +
                'placeholder=\'POST / PUT 时发送，例如 {"key": "value"}\'>' + escapeHtml(text(monitor.check_http_body)) + '</textarea>' +
                '</div>' +
                '</div>'
            );
        }
        if (def.key === 'api') {
            return (
                '<div class="form-grid cols-2">' +
                renderNumberField({
                    path: 'monitor.check_api_port',
                    label: '监听端口',
                    value: monitor.check_api_port,
                    min: 1,
                    max: 65535,
                    step: 1,
                    integer: true,
                    help: 'CLI 模式下自动监听此端口。'
                }) +
                renderSecretField({
                    path: 'monitor.check_api_auth_token',
                    label: '认证 Token（可选）',
                    value: monitor.check_api_auth_token,
                    placeholder: '留空则不验证',
                    type: 'text',
                    help: '请求需携带 Authorization: Bearer <token>。'
                }) +
                '<div class="callout info span-full">' +
                '<span class="callout-icon">' + icon('info', 17) + '</span>' +
                '<div>启用后，外部系统可调用 <code>POST http://&lt;host&gt;:&lt;port&gt;/api/trigger</code> 触发通知，' +
                '请求体可选传入 <code>{"message": "...", "project_name": "..."}</code>。</div>' +
                '</div>' +
                '</div>'
            );
        }
        return '';
    }

    function renderIncludeOptions(section, config, withTitles) {
        var channel = obj(config[section]);
        var baseItems = INCLUDE_FIELDS.map(function (item) {
            var path = section + '.include_' + item.key;
            var checked = channel['include_' + item.key] !== false;
            var inputId = fieldId(path);
            var titleInput = '';
            if (withTitles) {
                var titlePath = section + '.include_' + item.key + '_title';
                titleInput = (
                    '<input class="input input-sm" type="text" data-config="' + escapeAttr(titlePath) +
                    '" value="' + escapeAttr(text(channel['include_' + item.key + '_title'])) +
                    '" placeholder="字段标题" aria-label="' + escapeAttr(item.label) + '标题">'
                );
            }
            return (
                '<div class="include-option' + (checked ? '' : ' is-off') + '" data-include-option="' + escapeAttr(path) + '">' +
                '<label class="switch" title="包含' + escapeAttr(item.label) + '">' +
                '<input id="' + escapeAttr(inputId) + '" type="checkbox" data-config="' + escapeAttr(path) +
                '" data-include-toggle="' + escapeAttr(path) + '"' + (checked ? ' checked' : '') +
                ' aria-label="包含' + escapeAttr(item.label) + '">' +
                '<span class="switch-track"></span>' +
                '</label>' +
                '<div class="include-option-body">' +
                '<label class="include-label" for="' + escapeAttr(inputId) + '">' + escapeHtml(item.label) + '</label>' +
                titleInput +
                '</div>' +
                '</div>'
            );
        }).join('');

        var reportItems = REPORT_FIELDS.map(function (item) {
            var path = section + '.include_report_' + item.key;
            var checked = channel['include_report_' + item.key] !== false;
            var inputId = fieldId(path);
            return (
                '<div class="field switch-field" data-field-for="' + escapeAttr(path) + '">' +
                '<label class="switch-row" for="' + escapeAttr(inputId) + '">' +
                '<span class="switch">' +
                '<input id="' + escapeAttr(inputId) + '" type="checkbox" data-config="' + escapeAttr(path) + '"' +
                (checked ? ' checked' : '') + '>' +
                '<span class="switch-track"></span>' +
                '</span>' +
                '<span class="switch-copy"><span class="switch-label">' + escapeHtml(item.label) + '</span>' +
                '<span class="field-help">' + escapeHtml(item.help) + '</span></span>' +
                '</label>' +
                '</div>'
            );
        }).join('');

        return (
            '<details class="sub-details">' +
            '<summary><span>消息内容字段</span><span class="summary-meta">7 个基础字段 · 3 个报告选项</span></summary>' +
            '<div class="sub-details-body">' +
            '<div class="include-grid">' + baseItems + '</div>' +
            '<div class="sub-section-label">目录报告选项</div>' +
            '<div class="switch-grid">' + reportItems + '</div>' +
            '</div>' +
            '</details>'
        );
    }

    function renderCustomText(section, channel) {
        var enabled = bool(channel.custom_text_enabled);
        var mode = channel.custom_text_mode === 'append' ? 'append' : 'template';
        return (
            '<div class="custom-text-block">' +
            '<div class="switch-inline">' +
            '<label class="switch" title="启用自定义消息文本">' +
            '<input type="checkbox" data-config="' + escapeAttr(section + '.custom_text_enabled') + '" data-custom-toggle="' +
            escapeAttr(section) + '"' + (enabled ? ' checked' : '') + ' aria-label="启用自定义消息文本">' +
            '<span class="switch-track"></span>' +
            '</label>' +
            '<div><span class="switch-label">自定义消息文本</span>' +
            '<p class="field-help">覆盖或追加默认通知内容，支持 ${project_name}、${detail}、${duration} 等变量。</p></div>' +
            '</div>' +
            '<div class="custom-text-panel" data-custom-panel="' + escapeAttr(section) + '"' + (enabled ? '' : ' hidden') + '>' +
            '<div class="form-grid cols-2">' +
            renderSelectField({
                path: section + '.custom_text_mode',
                label: '文本使用方式',
                value: mode,
                options: [
                    { value: 'template', label: '完全自定义：替换默认消息' },
                    { value: 'append', label: '追加模式：保留默认消息并追加' }
                ]
            }) +
            '<div class="field">' +
            '<div class="field-label-row"><label class="field-label" for="' + escapeAttr(fieldId(section + '.custom_text')) +
            '">自定义文本</label></div>' +
            '<textarea class="textarea" id="' + escapeAttr(fieldId(section + '.custom_text')) + '" data-config="' +
            escapeAttr(section + '.custom_text') + '" rows="4" placeholder="支持 ${project_name}、${detail}、${duration} 等变量">' +
            escapeHtml(text(channel.custom_text)) + '</textarea>' +
            '</div>' +
            '</div>' +
            '</div>' +
            '</div>'
        );
    }

    function renderChannelCard(options) {
        var section = options.section;
        var channel = options.channel;
        var enabled = bool(channel.enabled);
        var bodyId = 'channel-body-' + section;
        var openCards = options.openCards || {};
        var hasStoredOpen = Object.prototype.hasOwnProperty.call(openCards, bodyId);
        var open = hasStoredOpen ? !!openCards[bodyId] : (enabled || options.forceOpen);
        return (
            '<section class="card config-card channel-card' + (enabled ? ' is-enabled' : '') +
            (open ? '' : ' collapsed') + '" data-channel-card="' + escapeAttr(section) + '">' +
            '<div class="config-card-head">' +
            '<div class="config-card-title">' +
            '<span class="icon-tile tone-' + escapeAttr(options.tone) + '">' + icon(options.iconName, 19) + '</span>' +
            '<div><h3>' + escapeHtml(options.title) + '</h3><p>' + escapeHtml(options.subtitle) + '</p></div>' +
            '</div>' +
            '<div class="config-card-controls">' +
            '<label class="switch" title="启用' + escapeAttr(options.title) + '">' +
            '<input type="checkbox" data-config="' + escapeAttr(section + '.enabled') + '" data-channel="' +
            escapeAttr(section) + '"' + (enabled ? ' checked' : '') + ' aria-label="启用' + escapeAttr(options.title) + '">' +
            '<span class="switch-track"></span>' +
            '</label>' +
            '<button type="button" class="icon-btn icon-btn-sm card-toggle" data-action="toggle-card" data-toggle-card="' + escapeAttr(bodyId) +
            '" aria-expanded="' + (open ? 'true' : 'false') + '" aria-controls="' + escapeAttr(bodyId) +
            '" aria-label="展开或收起' + escapeAttr(options.title) + '">' + icon('chevronDown', 16) + '</button>' +
            '</div>' +
            '</div>' +
            '<div class="config-card-body" id="' + escapeAttr(bodyId) + '"' + (open ? '' : ' hidden') + '>' +
            options.bodyHtml + '</div>' +
            '</section>'
        );
    }

    function renderGenericWebhookBody(generic) {
        var g = generic || {};
        var style = ['custom', 'text', 'markdown'].indexOf(g.style) === -1 ? 'custom' : g.style;
        var bodyValue = normalizeBody(g.body);
        var bodyId = fieldId('generic_webhook.body');
        var headersPretty = '{}';
        try {
            headersPretty = JSON.stringify(obj(g.headers), null, 2);
        } catch (error) {
            headersPretty = '{}';
        }

        var stylePanelCustom = (
            '<div data-style-panel="custom"' + (style === 'custom' ? '' : ' hidden') + '>' +
            renderJsonField({
                id: bodyId,
                path: 'generic_webhook.body',
                label: '自定义请求 Body（JSON 对象）',
                value: bodyValue,
                rows: 10,
                placeholder: '{"content": "[${project_name}] ${method}: ${detail}"}',
                actions: '<button type="button" class="btn btn-ghost btn-xs" data-action="format-json" data-target="' +
                    escapeAttr(bodyId) + '">' + icon('braces', 13) + ' 格式化</button>',
                help: '支持 ${...} 变量；切换到简洁文本或 Markdown 时，此 JSON 原样保留，仅替换 content 字段。' +
                    '原 content 中的静态 http(s) 链接（支持 [标签](https://...)、&lt;https://...&gt; 与旧式“标签行 + 裸 URL”）' +
                    '会去除 emoji 后按原顺序保留在末尾、名言之前。' +
                    '${anime_quote} 在原位置替换；无占位符且含 content 时，开启“显示名言”会追加在末尾。',
                vars: renderVarChips(bodyId),
                span: 2
            }) +
            '</div>'
        );

        var retainedHtml = (
            '<details class="sub-details retained-details">' +
            '<summary><span>查看保留的自定义 JSON</span><span class="summary-meta">仅替换 content 字段</span></summary>' +
            '<div class="sub-details-body">' +
            '<pre class="retained-json" data-retained-body></pre>' +
            '<p class="field-error" data-error-for="generic_webhook.body"></p>' +
            '<button type="button" class="btn btn-secondary btn-sm" data-action="edit-custom-json">' +
            icon('braces', 14) + ' 切换到自定义 JSON 编辑</button>' +
            '</div>' +
            '</details>'
        );

        var stylePanelText = (
            '<div data-style-panel="text"' + (style === 'text' ? '' : ' hidden') + '>' +
            '<div class="callout info">' +
            '<span class="callout-icon">' + icon('chat', 17) + '</span>' +
            '<div><strong>普通用户 · 简洁文本模式</strong>：TaskNya 自动生成适合 QQ 的纯文本摘要，仅替换请求 Body 中的 ' +
            '<code>content</code> 字段，其余 JSON 字段（如 <code>umo</code>、<code>message_type</code>）保持不变。' +
            '原 content 中的静态 http(s) 链接（支持 <code>[标签](https://...)</code> 与 <code>&lt;https://...&gt;</code>，' +
            '含中文标签与提取码，去 emoji）会按原顺序保留在末尾、名言之前；Markdown 链接在纯文本中显示为标签与地址，不输出原始语法。' +
            '摘要条目数量受上方“智能摘要上限”控制；开启“显示名言”时在末尾追加一句。</div>' +
            '</div>' +
            retainedHtml +
            '</div>'
        );

        var stylePanelMarkdown = (
            '<div data-style-panel="markdown"' + (style === 'markdown' ? '' : ' hidden') + '>' +
            '<div class="callout info">' +
            '<span class="callout-icon">' + icon('sparkles', 17) + '</span>' +
            '<div><strong>官方 Bot · Markdown 模式</strong>：TaskNya 自动生成结构化 Markdown 摘要，仅替换请求 Body 中的 ' +
            '<code>content</code> 字段，自定义 JSON 的其余字段保持不变。原 content 中的静态 http(s) 链接支持 ' +
            '<code>[标签](https://...)</code> 与 <code>&lt;https://...&gt;</code> 自动链接（含中文标签与提取码，去 emoji）：' +
            '旧式“上一行标签 + 下一行裸 URL”会转为单行 <code>[标签](URL)</code>，无标签链接使用 <code>&lt;URL&gt;</code>，' +
            '按原顺序保留在末尾、引用语录之前；含 <code>${...}</code> 的动态 URL 不提取，重复链接只展示一次。' +
            '开启“显示名言”时在末尾追加 <code>&gt; 语录</code>。</div>' +
            '</div>' +
            retainedHtml +
            '</div>'
        );

        return (
            '<div class="channel-body">' +
            '<div class="form-grid cols-2">' +
            renderTextField({
                path: 'generic_webhook.url',
                label: 'Webhook URL',
                value: g.url,
                placeholder: 'https://your-webhook-bridge.example.com/send',
                help: '填写接收 JSON 的 Webhook 地址；TaskNya 不直连 QQ。',
                span: 2
            }) +
            '</div>' +
            '<div class="form-grid cols-3" style="margin-top:14px">' +
            renderSelectField({
                path: 'generic_webhook.method',
                label: 'HTTP 方法',
                value: g.method || 'POST',
                options: ['POST', 'PUT', 'GET', 'DELETE', 'PATCH']
            }) +
            renderSelectField({
                path: 'generic_webhook.retry_count',
                label: '重试次数',
                value: g.retry_count === undefined ? 2 : g.retry_count,
                type: 'int',
                options: [
                    { value: '0', label: '不重试' },
                    { value: '1', label: '1 次' },
                    { value: '2', label: '2 次' },
                    { value: '3', label: '3 次' },
                    { value: '4', label: '4 次' },
                    { value: '5', label: '5 次' }
                ]
            }) +
            renderNumberField({
                path: 'generic_webhook.timeout',
                label: '请求超时',
                value: g.timeout,
                min: 1,
                step: 1,
                integer: true,
                suffix: '秒'
            }) +
            '</div>' +

            '<div class="style-section">' +
            '<div class="field-label-row"><span class="field-label">消息样式</span></div>' +
            renderSegmentedRadio({
                name: 'generic_style',
                path: 'generic_webhook.style',
                value: style,
                label: 'Webhook 消息样式',
                className: 'style-choice-group',
                options: [
                    { value: 'text', label: '普通用户 · 简洁文本', hint: '纯文本排版，普通账号可直接阅读' },
                    { value: 'markdown', label: '官方 Bot · Markdown', hint: '结构化 Markdown 排版，适合官方 Bot' },
                    { value: 'custom', label: '自定义 JSON', hint: '自行编写完整请求 Body' }
                ],
                extraAttr: ' data-style-radio'
            }) +
            '<p class="style-choice-help">样式只改变排版，发送账号由接收端决定。</p>' +
            renderPreviewPanel(style) +
            '<div class="form-grid cols-2 style-options">' +
            renderNumberField({
                path: 'generic_webhook.max_items',
                label: '智能摘要上限',
                value: g.max_items === undefined ? 10 : g.max_items,
                min: 1,
                max: 200,
                step: 1,
                integer: true,
                suffix: '条',
                help: '文本与 Markdown 摘要最多展示的条目数，超出后仅显示汇总数量。'
            }) +
            renderTextField({
                path: 'generic_webhook.report_url',
                label: '报告链接（可选）',
                value: g.report_url,
                placeholder: 'https://reports.example.com/task',
                help: '在通知中附带可访问的报告地址。'
            }) +
            '</div>' +
            '<div class="form-grid cols-2 style-options" style="margin-top:12px">' +
            renderSwitchField({
                path: 'generic_webhook.include_anime_quote',
                label: '显示名言',
                checked: g.include_anime_quote !== false,
                help: '关闭时不请求也不展示语录；旧配置未指定时沿用原 Body 是否包含 ${anime_quote}。',
                span: 2
            }) +
            '</div>' +
            stylePanelCustom +
            stylePanelText +
            stylePanelMarkdown +
            '<div data-summary-options' + (style === 'custom' ? ' hidden' : '') + '>' +
            renderIncludeOptions('generic_webhook', { generic_webhook: g }, true) +
            '</div>' +
            '</div>' +

            '<div class="style-section">' +
            renderHeadersEditor('generic_webhook.headers', g.headers) +
            '</div>' +

            '<div class="callout warning" style="margin-top:14px">' +
            '<span class="callout-icon">' + icon('shield', 17) + '</span>' +
            '<div>QQ 推送需通过你的 Webhook 中转服务完成，TaskNya 不直接连接 QQ；' +
            '已保存的 URL 或鉴权信息可能以 *** 显示，留空提交即保持不变。</div>' +
            '</div>' +
            '</div>'
        );
    }

    function renderPreviewPanel(style) {
        var currentStyle = ['custom', 'text', 'markdown'].indexOf(style) === -1 ? 'custom' : style;
        var testButtons = TEST_NOTIFICATION_CHANNELS.map(function (item) {
            return (
                '<div class="preview-test-item">' +
                '<span class="preview-test-channel">' + escapeHtml(item.label) + '</span>' +
                '<button type="button" class="btn btn-secondary btn-sm test-push-btn" data-action="test-notification"' +
                ' data-channel="' + escapeAttr(item.section) + '" data-channel-label="' + escapeAttr(item.label) +
                '" title="测试推送到' + escapeAttr(item.label) + '">' +
                icon('send', 13) + ' 测试推送</button>' +
                '</div>'
            );
        }).join('');
        return (
            '<section class="card preview-panel" id="previewPanel">' +
            '<div class="preview-head">' +
            '<div class="preview-head-title">' +
            '<span class="icon-tile tone-blue">' + icon('eye', 19) + '</span>' +
            '<div><h3>通知内容预览</h3><p>随样式选择自动更新，仅本地生成预览</p></div>' +
            '</div>' +
            '<div class="preview-actions">' +
            '<span class="preview-style-badge" id="previewStyleBadge">' + escapeHtml(getStyleLabel(currentStyle)) + '</span>' +
            '<button type="button" class="btn btn-ghost btn-sm" data-action="preview-toggle-raw" id="previewRawBtn"' +
            (currentStyle === 'markdown' ? '' : ' hidden') + '>查看原文</button>' +
            '<button type="button" class="btn btn-secondary btn-sm" data-action="preview-copy" id="previewCopyBtn">' +
            icon('copy', 14) + ' 复制</button>' +
            '<button type="button" class="btn btn-primary btn-sm" data-action="preview-generate" id="previewGenerateBtn">' +
            icon('refresh', 14) + ' 生成预览</button>' +
            '</div>' +
            '</div>' +
            '<div class="preview-test-bar">' +
            '<span class="preview-test-label">测试推送会真实发送当前表单，不保存配置，不触发监控</span>' +
            '<div class="preview-test-actions" aria-label="测试推送渠道">' + testButtons + '</div>' +
            '</div>' +
            '<div class="preview-body" id="previewBody">' +
            '<div class="preview-placeholder">' + icon('eye', 22) +
            '<p>选择样式或编辑配置后自动生成预览</p></div>' +
            '</div>' +
            '<p class="preview-test-status" id="testNotifyStatus" role="status" aria-live="polite" hidden></p>' +
            '</section>'
        );
    }

    function renderWebhookBody(channel) {
        var c = channel || {};
        return (
            '<div class="form-grid cols-2">' +
            renderTextField({
                path: 'webhook.url',
                label: '飞书机器人 Webhook URL',
                value: c.url,
                placeholder: 'https://open.feishu.cn/open-apis/bot/v2/hook/...',
                span: 2
            }) +
            renderTextField({
                path: 'webhook.title',
                label: '消息标题',
                value: c.title,
                placeholder: '任务完成通知'
            }) +
            renderSelectField({
                path: 'webhook.color',
                label: '卡片颜色',
                value: c.color || 'green',
                options: [
                    { value: 'green', label: '绿色' },
                    { value: 'blue', label: '蓝色' },
                    { value: 'red', label: '红色' },
                    { value: 'grey', label: '灰色' },
                    { value: 'turquoise', label: '青色' }
                ]
            }) +
            renderTextField({
                path: 'webhook.footer',
                label: '页脚信息',
                value: c.footer,
                placeholder: '此消息由 TaskNya 发送',
                span: 2
            }) +
            '<div class="span-full">' + renderCustomText('webhook', c) + '</div>' +
            '<div class="span-full">' + renderIncludeOptions('webhook', { webhook: c }, true) + '</div>' +
            '</div>'
        );
    }

    function renderWecomBody(channel) {
        var c = channel || {};
        return (
            '<div class="form-grid cols-2">' +
            renderTextField({
                path: 'wecom.url',
                label: '企业微信群机器人 Webhook URL',
                value: c.url,
                placeholder: 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...',
                span: 2
            }) +
            renderTextField({
                path: 'wecom.title',
                label: '消息标题',
                value: c.title
            }) +
            renderTextField({
                path: 'wecom.footer',
                label: '页脚信息',
                value: c.footer
            }) +
            renderSelectField({
                path: 'wecom.msg_type',
                label: '消息格式',
                value: c.msg_type || 'markdown',
                options: [
                    { value: 'markdown', label: 'Markdown' },
                    { value: 'text', label: '纯文本' }
                ]
            }) +
            '<div class="span-full">' + renderCustomText('wecom', c) + '</div>' +
            '<div class="span-full">' + renderIncludeOptions('wecom', { wecom: c }, false) + '</div>' +
            '</div>'
        );
    }

    function renderEmailBody(channel) {
        var c = channel || {};
        return (
            '<div class="form-grid cols-2">' +
            renderTextField({
                path: 'email.smtp_server',
                label: 'SMTP 服务器',
                value: c.smtp_server,
                placeholder: 'smtp.qq.com'
            }) +
            renderNumberField({
                path: 'email.smtp_port',
                label: 'SMTP 端口',
                value: c.smtp_port,
                min: 1,
                max: 65535,
                step: 1,
                integer: true
            }) +
            renderTextField({
                path: 'email.smtp_user',
                label: 'SMTP 用户名',
                value: c.smtp_user,
                placeholder: 'name@example.com'
            }) +
            renderSecretField({
                path: 'email.smtp_password',
                label: 'SMTP 密码 / 授权码',
                value: c.smtp_password,
                placeholder: '输入邮箱授权码',
                type: 'password',
                help: '已保存的密码以 *** 返回，留空保持不变。'
            }) +
            renderTextField({
                path: 'email.sender',
                label: '发件人',
                value: c.sender,
                placeholder: '留空则使用 SMTP 用户名'
            }) +
            renderTextField({
                path: 'email.recipient',
                label: '收件人',
                value: c.recipient,
                placeholder: '多个地址用逗号或分号分隔'
            }) +
            renderSwitchField({
                path: 'email.use_ssl',
                label: '使用 SSL 连接',
                checked: c.use_ssl !== false,
                help: '关闭后将尝试 STARTTLS。'
            }) +
            '<div class="field"></div>' +
            renderTextField({
                path: 'email.title',
                label: '邮件标题',
                value: c.title
            }) +
            renderTextField({
                path: 'email.footer',
                label: '页脚信息',
                value: c.footer
            }) +
            '<div class="span-full">' + renderCustomText('email', c) + '</div>' +
            '<div class="span-full">' + renderIncludeOptions('email', { email: c }, false) + '</div>' +
            '</div>'
        );
    }

    function renderNotifications(container, config, options) {
        var settings = options || {};
        var openCards = settings.openCards || moduleState.openCards || {};
        moduleState.openCards = openCards;
        var channels = [config.webhook, config.generic_webhook, config.wecom, config.email];
        var enabledCount = channels.filter(function (channel) {
            return bool(channel && channel.enabled);
        }).length;
        var html =
            '<div class="panel-stack">' +
            '<div class="section-heading">' +
            '<div><h2>通知渠道</h2><p>触发后按已启用的渠道发送通知，可同时启用多个</p></div>' +
            '<span class="section-chip" id="enabledChannelCount">' + enabledCount + ' 个渠道已启用</span>' +
            '</div>' +
            renderChannelCard({
                section: 'generic_webhook',
                channel: config.generic_webhook,
                title: '通用 Webhook · QQ 推送',
                subtitle: '通过 Webhook 中转发送 QQ 通知，支持简洁文本与 Markdown',
                iconName: 'chat',
                tone: 'indigo',
                forceOpen: true,
                openCards: openCards,
                bodyHtml: renderGenericWebhookBody(config.generic_webhook)
            }) +
            renderChannelCard({
                section: 'webhook',
                channel: config.webhook,
                title: '飞书机器人',
                subtitle: '发送自定义卡片消息到飞书群聊',
                iconName: 'send',
                tone: 'blue',
                openCards: openCards,
                bodyHtml: renderWebhookBody(config.webhook)
            }) +
            renderChannelCard({
                section: 'wecom',
                channel: config.wecom,
                title: '企业微信',
                subtitle: '通过群机器人发送 Markdown 或纯文本消息',
                iconName: 'wechat',
                tone: 'green',
                openCards: openCards,
                bodyHtml: renderWecomBody(config.wecom)
            }) +
            renderChannelCard({
                section: 'email',
                channel: config.email,
                title: '邮件通知',
                subtitle: '通过 SMTP 发送 HTML 格式任务通知',
                iconName: 'mail',
                tone: 'orange',
                openCards: openCards,
                bodyHtml: renderEmailBody(config.email)
            }) +
            '</div>';
        container.innerHTML = html;
    }

    function getCheckedValue(root, path) {
        var checked = root.querySelector('[data-config="' + path + '"]:checked');
        return checked ? checked.value : null;
    }

    function getInputValue(root, path) {
        var input = root.querySelector('[data-config="' + path + '"]');
        return input ? input.value : '';
    }

    function summarizeMonitorFromDom(root, key) {
        if (key === 'file') {
            var filePath = getInputValue(root, 'monitor.check_file_path').trim();
            return filePath || '未填写文件路径';
        }
        if (key === 'log') {
            var logPath = getInputValue(root, 'monitor.check_log_path').trim();
            var markerCount = root.querySelectorAll('[data-tags="monitor.check_log_markers"] .tag-chip').length;
            var entry = root.querySelector('[data-tags="monitor.check_log_markers"] .tag-entry');
            if (entry && entry.value.trim()) markerCount += 1;
            return (logPath || '未填写日志路径') + (markerCount ? ' · ' + markerCount + ' 个关键词' : '');
        }
        if (key === 'gpu') {
            var mode = getInputValue(root, 'monitor.check_gpu_power_trigger_mode') || 'below';
            var threshold = getInputValue(root, 'monitor.check_gpu_power_threshold') || '0';
            var ids = getInputValue(root, 'monitor.check_gpu_power_gpu_ids').trim() || 'all';
            return (mode === 'above' ? '高于 ' : '低于 ') + threshold + ' W · GPU ' + ids;
        }
        if (key === 'directory') {
            var source = getCheckedValue(root, 'monitor.check_directory_source') || 'path';
            var dirPath = getInputValue(root, 'monitor.check_directory_path').trim();
            return (source === 'webdav' ? 'WebDAV' : '本地') + ' · ' + (dirPath || '未填写目录');
        }
        if (key === 'http') {
            var method = getInputValue(root, 'monitor.check_http_method') || 'GET';
            var url = getInputValue(root, 'monitor.check_http_url').trim();
            return method + ' ' + (url || '未填写 URL');
        }
        if (key === 'api') {
            var port = getInputValue(root, 'monitor.check_api_port').trim() || '9870';
            return '端口 ' + port;
        }
        return '';
    }

    function renderConditionNode(root, def) {
        return (
            '<button type="button" class="condition-node is-active" data-action="condition-node" data-monitor="' +
            escapeAttr(def.key) + '" aria-pressed="true" title="点击移除该条件">' +
            '<span class="icon-tile tone-' + def.tone + '">' + icon(def.icon, 17) + '</span>' +
            '<span class="condition-node-text">' +
            '<span class="condition-node-title">' + escapeHtml(def.label) + '</span>' +
            '<span class="condition-node-summary">' + escapeHtml(summarizeMonitorFromDom(root, def.key)) + '</span>' +
            '</span>' +
            '</button>'
        );
    }

    function renderConditionFlow(root) {
        var flow = root.querySelector('#conditionFlow');
        if (!flow) return;
        var mode = getCheckedValue(root, 'monitor.condition_mode') || 'single';
        var active = MONITOR_DEFS.filter(function (def) {
            var input = root.querySelector('input[data-monitor="' + def.key + '"]');
            return input && input.checked;
        });
        var hint = root.querySelector('#conditionHint');
        if (!active.length) {
            flow.innerHTML =
                '<div class="condition-empty">' + icon('sliders', 18) +
                '<span>尚未启用监控条件，打开下方任一监控开关即可加入组合。</span></div>';
        } else {
            var connector = mode === 'or' ? '或' : mode === 'and' ? '且' : '单一';
            flow.innerHTML = active.map(function (def, index) {
                var prefix = index > 0
                    ? '<span class="condition-connector" aria-hidden="true">' + connector + '</span>'
                    : '';
                return prefix + renderConditionNode(root, def);
            }).join('');
        }
        if (hint) {
            if (!active.length) {
                hint.textContent = '提示：启用一个或多个监控方式后，这里会实时显示条件组合。';
                hint.className = 'condition-hint';
            } else if (mode === 'single') {
                if (active.length > 1) {
                    hint.textContent = '当前为单一条件但启用了多个监控；建议切换为“任一满足”或“全部满足”以明确判定逻辑。';
                    hint.className = 'condition-hint is-warning';
                } else {
                    hint.textContent = '单一条件：仅使用当前启用的监控方式。';
                    hint.className = 'condition-hint';
                }
            } else if (mode === 'or') {
                hint.textContent = '任一满足：任一已启用监控触发时，任务即完成并发送通知。';
                hint.className = 'condition-hint';
            } else {
                hint.textContent = '全部满足：全部已启用监控同时满足时，任务才完成并发送通知。';
                hint.className = 'condition-hint';
            }
        }
    }

    function updateSourceUI(root) {
        var source = getCheckedValue(root, 'monitor.check_directory_source') || 'path';
        root.querySelectorAll('[data-source-panel]').forEach(function (panel) {
            panel.hidden = panel.dataset.sourcePanel !== source;
        });
        var label = root.querySelector('[data-path-label]');
        var help = root.querySelector('[data-path-help]');
        var input = root.querySelector('[data-path-input]');
        if (label) label.textContent = source === 'webdav' ? '远程目录（相对 WebDAV 根）' : '监控目录路径';
        if (help) {
            help.innerHTML = source === 'webdav'
                ? '填写相对 WebDAV 根目录的路径，例如 <code>/team/output</code>。'
                : '本地绝对路径或相对路径，例如 <code>/data/output</code> 或 <code>D:\\outputs</code>。';
        }
        if (input) input.placeholder = source === 'webdav' ? '/projects/output' : '/data/output 或 D:\\outputs';
    }

    function syncConditionalFields(root) {
        if (!root || !root.querySelectorAll) return;
        root.querySelectorAll('[data-show-when-window]').forEach(function (block) {
            var control = root.querySelector('[data-config="' + block.dataset.showWhenWindow + '"]');
            var windowSeconds = control ? parseFloat(control.value) : 0;
            var hidden = !(isFinite(windowSeconds) && windowSeconds > 0);
            if (hidden && block.querySelector && block.querySelector('.field.has-error, .field-error.is-visible')) {
                hidden = false;
            }
            block.hidden = hidden;
        });
        root.querySelectorAll('[data-show-when-checked]').forEach(function (block) {
            var control = root.querySelector('[data-config="' + block.dataset.showWhenChecked + '"]');
            var hidden = !(control && control.checked);
            if (hidden && block.querySelector && block.querySelector('.field.has-error, .field-error.is-visible')) {
                hidden = false;
            }
            block.hidden = hidden;
        });
    }

    function updateTimeoutUI(root) {
        root.querySelectorAll('[data-null-toggle]').forEach(function (toggle) {
            var field = toggle.closest('.duration-field');
            if (!field) return;
            var controls = field.querySelectorAll('.duration-control input, .duration-control select');
            controls.forEach(function (control) {
                control.disabled = toggle.checked;
            });
            field.classList.toggle('is-null', toggle.checked);
        });
    }

    function syncCustomPanels(root) {
        root.querySelectorAll('[data-custom-toggle]').forEach(function (toggle) {
            var panel = root.querySelector('[data-custom-panel="' + toggle.dataset.customToggle + '"]');
            if (panel) panel.hidden = !toggle.checked;
        });
    }

    function syncIncludeOptions(root) {
        root.querySelectorAll('[data-include-toggle]').forEach(function (checkbox) {
            var option = checkbox.closest('[data-include-option]');
            if (option) option.classList.toggle('is-off', !checkbox.checked);
        });
    }

    function syncStyleUI(root) {
        var style = getCheckedValue(root, 'generic_webhook.style') || 'custom';
        root.querySelectorAll('[data-style-panel]').forEach(function (panel) {
            panel.hidden = panel.dataset.stylePanel !== style;
        });
        root.querySelectorAll('[data-summary-options]').forEach(function (panel) {
            panel.hidden = style === 'custom';
        });
    }

    function updateRetainedBody(root) {
        var area = root.querySelector('[data-json-field="generic_webhook.body"]');
        if (!area) return;
        var raw = area.value;
        var pretty = raw;
        var valid = false;
        try {
            var parsed = JSON.parse(raw);
            if (U.isPlainObject(parsed)) {
                pretty = JSON.stringify(parsed, null, 2);
                valid = true;
            }
        } catch (error) {
            valid = false;
        }
        root.querySelectorAll('[data-retained-body]').forEach(function (pre) {
            pre.textContent = valid ? pretty : (raw || '（空）');
            pre.classList.toggle('is-invalid', !valid);
        });
    }

    function syncJsonStatuses(root) {
        root.querySelectorAll('[data-json-field]').forEach(function (area) {
            var path = area.dataset.jsonField;
            var status = root.querySelector('[data-json-status="' + path + '"]');
            if (!status) return;
            var raw = area.value.trim();
            var valid = false;
            if (path === 'monitor.check_http_headers' && !raw) {
                valid = true;
            } else {
                try {
                    var parsed = JSON.parse(raw);
                    valid = U.isPlainObject(parsed);
                } catch (error) {
                    valid = false;
                }
            }
            status.textContent = valid ? 'JSON 有效' : 'JSON 格式有误';
            status.classList.toggle('is-valid', valid);
            status.classList.toggle('is-invalid', !valid);
        });
    }

    function syncHeadersModeUI(editor) {
        if (!editor) return;
        var mode = editor.dataset.mode || 'fields';
        editor.querySelectorAll('[data-action="headers-mode"]').forEach(function (button) {
            button.setAttribute('aria-pressed', button.dataset.mode === mode ? 'true' : 'false');
        });
        var fields = editor.querySelector('[data-headers-fields]');
        var rawPanel = editor.querySelector('[data-headers-raw-panel]');
        if (fields) fields.hidden = mode !== 'fields';
        if (rawPanel) rawPanel.hidden = mode !== 'raw';
    }

    function updateEnabledChannelCount(root) {
        var count = root.querySelectorAll('input[data-channel]:checked').length;
        var label = root.querySelector('#enabledChannelCount');
        if (label) label.textContent = count + ' 个渠道已启用';
    }

    function syncUI(root, options) {
        var settings = options || {};
        if (!root) return;
        root.querySelectorAll('input[data-monitor]').forEach(function (checkbox) {
            var key = checkbox.dataset.monitor;
            var card = root.querySelector('[data-monitor-card="' + key + '"]');
            if (!card) return;
            card.classList.toggle('is-enabled', checkbox.checked);
        });
        root.querySelectorAll('input[data-channel]').forEach(function (checkbox) {
            var section = checkbox.dataset.channel;
            var card = root.querySelector('[data-channel-card="' + section + '"]');
            if (!card) return;
            card.classList.toggle('is-enabled', checkbox.checked);
        });
        root.querySelectorAll('[data-headers-editor]').forEach(syncHeadersModeUI);
        updateSourceUI(root);
        syncConditionalFields(root);
        updateTimeoutUI(root);
        syncCustomPanels(root);
        syncIncludeOptions(root);
        syncStyleUI(root);
        updateEnabledChannelCount(root);
        syncJsonStatuses(root);
        updateRetainedBody(root);
        renderConditionFlow(root);
        if (!settings.skipPreviewBadge && typeof settings.onStyleChange === 'function') {
            settings.onStyleChange(getCheckedValue(root, 'generic_webhook.style') || 'custom');
        }
    }

    function syncLive(root) {
        if (!root) return;
        renderConditionFlow(root);
        syncConditionalFields(root);
        updateRetainedBody(root);
        syncJsonStatuses(root);
    }

    function collectTags(container) {
        var values = [];
        var seen = {};
        function push(raw) {
            var value = text(raw).trim();
            if (value && !seen[value]) {
                seen[value] = true;
                values.push(value);
            }
        }
        container.querySelectorAll('[data-chip-value]').forEach(function (chip) {
            push(chip.dataset.chipValue);
        });
        var entry = container.querySelector('.tag-entry');
        if (entry && entry.value.trim()) {
            entry.value.split(/[,，\n]/).forEach(push);
        }
        return values;
    }

    function collectActionRules(root) {
        var rules = {};
        root.querySelectorAll('[data-action-rule-row]').forEach(function (row) {
            var actionInput = row.querySelector('[data-rule-action]');
            var keywordInput = row.querySelector('[data-rule-keywords]');
            var action = actionInput ? actionInput.value.trim() : '';
            if (!action) return;
            var keywords = (keywordInput ? keywordInput.value : '').split(/[,，]/).map(function (item) {
                return item.trim();
            }).filter(Boolean);
            rules[action] = keywords;
        });
        return rules;
    }

    function collectHeaderRows(editor) {
        var headers = {};
        editor.querySelectorAll('[data-header-row]').forEach(function (row) {
            var keyInput = row.querySelector('[data-header-key]');
            var valueInput = row.querySelector('[data-header-value]');
            var key = keyInput ? keyInput.value.trim() : '';
            if (!key) return;
            var value = '';
            if (valueInput) {
                if (valueInput.dataset.masked === 'true' && valueInput.value === '') {
                    value = valueInput.dataset.original || '***';
                } else {
                    value = valueInput.value;
                }
            }
            headers[key] = value;
        });
        return headers;
    }

    function renderHeaderRowsFromObject(headers) {
        var keys = Object.keys(obj(headers));
        if (!keys.length) return renderHeaderRow('', '', false);
        return keys.map(function (key) {
            return renderHeaderRow(key, headers[key], U.isMasked(headers[key]));
        }).join('');
    }

    function pushIssue(issues, key, message, elementId) {
        for (var i = 0; i < issues.length; i += 1) {
            if (issues[i].key === key) return;
        }
        issues.push({ key: key, message: message, elementId: elementId || '' });
    }

    function read(root, baseConfig, options) {
        var settings = options || {};
        var issues = [];
        var config = U.deepClone(baseConfig || createDefaultConfig(''));
        ['monitor', 'webhook', 'generic_webhook', 'wecom', 'email'].forEach(function (section) {
            if (!U.isPlainObject(config[section])) config[section] = {};
        });

        var nameInput = root.querySelector('#taskNameInput');
        var name = nameInput ? nameInput.value.trim() : '';
        if (!settings.ignoreName && !name) {
            issues.push({ key: 'task_name', message: '请输入任务名称', elementId: 'taskNameInput' });
        }

        root.querySelectorAll('[data-config]').forEach(function (element) {
            var path = element.dataset.config;
            var value;
            if (element.type === 'checkbox') {
                value = !!element.checked;
            } else if (element.type === 'radio') {
                if (!element.checked) return;
                value = element.value;
            } else {
                if (element.dataset.masked === 'true' && element.value === '') {
                    value = element.dataset.cleared === 'true' ? '' : (element.dataset.original || '***');
                } else {
                    value = element.value;
                }
                if (element.dataset.type === 'int') {
                    var intValue = parseInt(value, 10);
                    value = isNaN(intValue) ? 0 : intValue;
                } else if (element.dataset.type === 'number') {
                    var floatValue = parseFloat(value);
                    value = isNaN(floatValue) ? 0 : floatValue;
                }
            }
            U.setPath(config, path, value);
        });

        root.querySelectorAll('[data-seconds-value]').forEach(function (input) {
            var path = input.dataset.secondsValue;
            if (input.dataset.nullable === 'true') {
                var toggle = root.querySelector('[data-null-toggle="' + path + '"]');
                if (toggle && toggle.checked) {
                    U.setPath(config, path, null);
                    return;
                }
            }
            var unitSelect = root.querySelector('[data-seconds-unit="' + path + '"]');
            var unit = unitSelect ? (parseFloat(unitSelect.value) || 1) : 1;
            var rawNumber = parseFloat(input.value);
            var seconds = Math.round((isFinite(rawNumber) ? rawNumber : 0) * unit);
            U.setPath(config, path, Math.max(0, seconds));
            if (path === 'monitor.check_interval' && seconds < 1) {
                pushIssue(issues, path, '检查间隔需大于 0', input.id);
            } else if (path === 'monitor.timeout' && seconds < 1) {
                pushIssue(issues, path, '监控持续时间需大于 0，或勾选不限时长', input.id);
            } else if (path === 'monitor.logprint' && seconds < 0) {
                pushIssue(issues, path, '日志打印间隔不能小于 0', input.id);
            }
        });

        root.querySelectorAll('[data-tags]').forEach(function (container) {
            U.setPath(config, container.dataset.tags, collectTags(container));
        });

        var rulesField = root.querySelector('[data-field-for="monitor.check_directory_action_keywords"]');
        if (rulesField) {
            config.monitor.check_directory_action_keywords = collectActionRules(rulesField);
        }

        var headersEditor = root.querySelector('[data-headers-editor]');
        if (headersEditor) {
            var headersPath = headersEditor.dataset.headersEditor || 'generic_webhook.headers';
            var headersMode = headersEditor.dataset.mode || 'fields';
            var headersValue = {};
            var headersValid = true;
            if (headersMode === 'raw') {
                var rawArea = headersEditor.querySelector('[data-headers-raw]');
                var rawText = rawArea ? rawArea.value.trim() : '';
                if (!rawText) {
                    headersValue = {};
                } else {
                    try {
                        var parsedHeaders = JSON.parse(rawText);
                        if (!U.isPlainObject(parsedHeaders)) throw new Error('not object');
                        headersValue = parsedHeaders;
                    } catch (error) {
                        headersValid = false;
                        headersValue = U.deepClone(U.getPath(baseConfig, headersPath, {}));
                    }
                }
            } else {
                headersValue = collectHeaderRows(headersEditor);
            }
            U.setPath(config, headersPath, headersValue);
            if (!headersValid) {
                pushIssue(issues, headersPath, '请求头需为有效的 JSON 对象', rawArea ? rawArea.id : '');
            }
        }

        root.querySelectorAll('[data-json-field]').forEach(function (area) {
            var path = area.dataset.jsonField;
            var raw = area.value;
            if (path === 'generic_webhook.body') {
                var bodyValid = false;
                try {
                    var parsedBody = JSON.parse(raw);
                    bodyValid = U.isPlainObject(parsedBody);
                } catch (error) {
                    bodyValid = false;
                }
                U.setPath(config, path, raw);
                if (!bodyValid) {
                    pushIssue(issues, path, '自定义请求 Body 需为有效的 JSON 对象', area.id);
                }
            } else {
                var trimmed = raw.trim();
                if (!trimmed) {
                    U.setPath(config, path, {});
                } else {
                    try {
                        var parsedJson = JSON.parse(trimmed);
                        if (!U.isPlainObject(parsedJson)) throw new Error('not object');
                        U.setPath(config, path, parsedJson);
                    } catch (error) {
                        U.setPath(config, path, U.deepClone(U.getPath(baseConfig, path, {})));
                        pushIssue(issues, path, '请求头需为有效的 JSON 对象', area.id);
                    }
                }
            }
        });

        function checkNumber(path, label, min, max, integer, exclusiveMin) {
            var input = root.querySelector('[data-config="' + path + '"]');
            var elementId = input ? input.id : '';
            var rawValue = U.getPath(config, path);
            if (rawValue === '' || rawValue === null || rawValue === undefined || !isFinite(Number(rawValue))) {
                pushIssue(issues, path, label + '需为有效数字', elementId);
                return;
            }
            var number = Number(rawValue);
            if (integer && !Number.isInteger(number)) {
                pushIssue(issues, path, label + '需为整数', elementId);
                return;
            }
            if (min !== undefined && (exclusiveMin ? number <= min : number < min)) {
                pushIssue(
                    issues,
                    path,
                    exclusiveMin ? label + '需大于 ' + min : label + '不能小于 ' + min,
                    elementId
                );
            } else if (max !== undefined && number > max) {
                pushIssue(issues, path, label + '不能大于 ' + max, elementId);
            }
        }

        function checkRelationship(childPath, parentPath, childLabel, parentLabel) {
            var childRaw = U.getPath(config, childPath);
            var parentRaw = U.getPath(config, parentPath);
            if (childRaw === '' || parentRaw === '' || childRaw === null || parentRaw === null ||
                childRaw === undefined || parentRaw === undefined) {
                return;
            }
            var child = Number(childRaw);
            var parent = Number(parentRaw);
            if (!isFinite(child) || !isFinite(parent) || child <= parent) return;
            var input = root.querySelector('[data-config="' + childPath + '"]');
            pushIssue(issues, childPath, childLabel + '不能大于' + parentLabel, input ? input.id : '');
        }

        checkNumber('monitor.check_file_recheck_delay', '稳定时长', 0, undefined, false);
        checkNumber('monitor.check_file_sample_interval', '采样间隔', 0, undefined, false, true);
        checkNumber('monitor.check_directory_recheck_delay', '稳定时长', 0, undefined, false);
        checkNumber('monitor.check_directory_sample_interval', '采样间隔', 0, undefined, false, true);
        checkNumber('monitor.check_directory_merge_quiet', '静默时长', 0, undefined, false);
        checkNumber('monitor.check_directory_merge_max_wait', '最长等待', 0, undefined, false, true);
        checkNumber('monitor.check_directory_merge_min_interval', '推送最小间隔', 0, undefined, false);
        checkNumber('monitor.check_directory_fold_min', '分卷折叠最低数量', 2, undefined, true);
        checkRelationship(
            'monitor.check_directory_merge_quiet',
            'monitor.check_directory_merge_max_wait',
            '静默时长',
            '最长等待'
        );
        checkRelationship(
            'monitor.check_directory_merge_min_interval',
            'monitor.check_directory_merge_max_wait',
            '推送最小间隔',
            '最长等待'
        );
        checkNumber('monitor.check_gpu_power_threshold', '功耗阈值', 0, undefined, false);
        checkNumber('monitor.check_gpu_power_consecutive_checks', '连续检测次数', 1, undefined, true);
        checkNumber('monitor.check_http_expected_status', '期望状态码', 100, 599, true);
        checkNumber('monitor.check_http_timeout', '请求超时', 1, undefined, true);
        checkNumber('monitor.check_api_port', '监听端口', 1, 65535, true);
        checkNumber('generic_webhook.retry_count', '重试次数', 0, 5, true);
        checkNumber('generic_webhook.timeout', '请求超时', 1, undefined, true);
        checkNumber('generic_webhook.max_items', '智能摘要上限', 1, 200, true);
        checkNumber('email.smtp_port', 'SMTP 端口', 1, 65535, true);

        return {
            name: name,
            config: config,
            issues: issues,
            valid: issues.length === 0
        };
    }

    function showIssues(root, issues) {
        if (!root) return;
        root.querySelectorAll('.field.has-error, .headers-editor.has-error, .tag-editor.has-error').forEach(function (element) {
            element.classList.remove('has-error');
        });
        root.querySelectorAll('[aria-invalid="true"]').forEach(function (element) {
            element.removeAttribute('aria-invalid');
        });
        root.querySelectorAll('[data-error-for]').forEach(function (element) {
            element.textContent = '';
            element.classList.remove('is-visible');
        });
        (issues || []).forEach(function (issue) {
            root.querySelectorAll('[data-error-for="' + issue.key + '"]').forEach(function (element) {
                element.textContent = issue.message;
                element.classList.add('is-visible');
            });
            if (issue.key === 'generic_webhook.headers') {
                var editor = root.querySelector('[data-headers-editor]');
                if (editor) editor.classList.add('has-error');
            }
            if (issue.elementId) {
                var input = root.querySelector('#' + issue.elementId);
                if (input) {
                    input.setAttribute('aria-invalid', 'true');
                    var field = input.closest('.field, .headers-editor, .tag-editor');
                    if (field) field.classList.add('has-error');
                    if (input.dataset.jsonField === 'generic_webhook.body') {
                        root.querySelectorAll('[data-style-panel] .field.has-error').forEach(function (node) {
                            node.classList.add('has-error');
                        });
                    }
                }
            }
        });
        syncConditionalFields(root);
    }

    function commitTagEntries(container) {
        var entry = container.querySelector('.tag-entry');
        if (!entry) return false;
        var pieces = entry.value.split(/[,，\n]/).map(function (item) {
            return item.trim();
        }).filter(Boolean);
        if (!pieces.length) {
            entry.focus();
            return false;
        }
        var seen = {};
        container.querySelectorAll('[data-chip-value]').forEach(function (chip) {
            seen[chip.dataset.chipValue] = true;
        });
        var chipsWrap = container.querySelector('.tag-chips');
        pieces.forEach(function (piece) {
            if (seen[piece]) return;
            seen[piece] = true;
            var wrapper = document.createElement('div');
            wrapper.innerHTML = renderTagChips([piece]);
            var chip = wrapper.firstElementChild;
            if (chip) chipsWrap.insertBefore(chip, entry);
        });
        entry.value = '';
        entry.focus();
        return true;
    }

    var FORM_ACTIONS = [
        'toggle-card',
        'add-chip',
        'remove-chip',
        'add-action-rule',
        'remove-action-rule',
        'add-header',
        'remove-header',
        'headers-mode',
        'format-json',
        'insert-var',
        'edit-custom-json',
        'clear-secret',
        'condition-node'
    ];

    function rememberCardOpen(bodyId, open) {
        if (!bodyId) return;
        if (!moduleState.openCards) moduleState.openCards = {};
        moduleState.openCards[bodyId] = !!open;
    }

    function setCardOpen(card, body, toggle, open) {
        if (card) card.classList.toggle('collapsed', !open);
        if (body) body.hidden = !open;
        if (toggle) toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    }

    function openCardFor(control) {
        var card = control ? control.closest('.config-card') : null;
        if (!card) return;
        var body = card.querySelector('.config-card-body');
        var toggle = card.querySelector('.card-toggle');
        setCardOpen(card, body, toggle, true);
        if (body && body.id) rememberCardOpen(body.id, true);
    }

    function handleClick(event, root) {
        var target = event.target && event.target.closest
            ? event.target.closest('[data-action], [data-toggle-card]')
            : null;
        if (!target || !root.contains(target)) return { handled: false, dirty: false };
        var action = target.dataset.action || (target.dataset.toggleCard ? 'toggle-card' : '');
        if (FORM_ACTIONS.indexOf(action) === -1) return { handled: false, dirty: false };
        event.preventDefault();

        if (action === 'toggle-card') {
            var bodyId = target.dataset.toggleCard;
            var body = document.getElementById(bodyId) || root.querySelector('#' + bodyId);
            var card = target.closest('.config-card');
            if (body && card) {
                var collapsed = body.hidden || card.classList.contains('collapsed');
                setCardOpen(card, body, target, collapsed);
                rememberCardOpen(bodyId, collapsed);
            }
            return { handled: true, dirty: false };
        }

        if (action === 'add-chip') {
            var editor = target.closest('.tag-editor');
            if (!editor) return { handled: true, dirty: false };
            var changed = commitTagEntries(editor);
            return { handled: true, dirty: changed };
        }

        if (action === 'remove-chip') {
            var chip = target.closest('.tag-chip');
            var chipEditor = target.closest('.tag-editor');
            if (chip && chipEditor) {
                chip.remove();
                var entry = chipEditor.querySelector('.tag-entry');
                if (entry) entry.focus();
            }
            return { handled: true, dirty: true };
        }

        if (action === 'add-action-rule') {
            var rulesField = target.closest('[data-field-for="monitor.check_directory_action_keywords"]');
            var rulesRoot = rulesField ? rulesField.querySelector('[data-action-rules]') : null;
            if (rulesRoot) {
                rulesRoot.insertAdjacentHTML('beforeend', renderActionRuleRow('', ''));
                var newRow = rulesRoot.lastElementChild;
                if (newRow) {
                    var firstInput = newRow.querySelector('input');
                    if (firstInput) firstInput.focus();
                }
            }
            return { handled: true, dirty: true };
        }

        if (action === 'remove-action-rule') {
            var ruleRow = target.closest('[data-action-rule-row]');
            if (ruleRow) ruleRow.remove();
            return { handled: true, dirty: true };
        }

        if (action === 'add-header') {
            var headersEditor = target.closest('[data-headers-editor]');
            var rowsWrap = headersEditor ? headersEditor.querySelector('[data-headers-rows]') : null;
            if (rowsWrap) {
                rowsWrap.insertAdjacentHTML('beforeend', renderHeaderRow('', '', false));
                var newHeaderRow = rowsWrap.lastElementChild;
                if (newHeaderRow) {
                    var keyInput = newHeaderRow.querySelector('[data-header-key]');
                    if (keyInput) keyInput.focus();
                }
            }
            return { handled: true, dirty: true };
        }

        if (action === 'remove-header') {
            var headerRow = target.closest('[data-header-row]');
            var headerRowsWrap = headerRow ? headerRow.parentElement : null;
            if (headerRow) headerRow.remove();
            if (headerRowsWrap && !headerRowsWrap.querySelector('[data-header-row]')) {
                headerRowsWrap.innerHTML = renderHeaderRow('', '', false);
            }
            return { handled: true, dirty: true };
        }

        if (action === 'headers-mode') {
            var modeEditor = target.closest('[data-headers-editor]');
            if (!modeEditor) return { handled: true, dirty: false };
            var nextMode = target.dataset.mode;
            var currentMode = modeEditor.dataset.mode || 'fields';
            if (nextMode === currentMode) return { handled: true, dirty: false };
            var errorEl = modeEditor.querySelector('[data-error-for]');
            var rawArea = modeEditor.querySelector('[data-headers-raw]');
            var rowsContainer = modeEditor.querySelector('[data-headers-rows]');
            if (nextMode === 'raw') {
                if (rawArea) rawArea.value = JSON.stringify(collectHeaderRows(modeEditor), null, 2);
                modeEditor.dataset.mode = 'raw';
                modeEditor.classList.remove('has-error');
                if (errorEl) {
                    errorEl.textContent = '';
                    errorEl.classList.remove('is-visible');
                }
                syncHeadersModeUI(modeEditor);
                return { handled: true, dirty: false };
            }
            var parsed = null;
            var rawValue = rawArea ? rawArea.value.trim() : '';
            if (!rawValue) {
                parsed = {};
            } else {
                try {
                    var candidate = JSON.parse(rawValue);
                    if (!U.isPlainObject(candidate)) throw new Error('not object');
                    parsed = candidate;
                } catch (error) {
                    parsed = null;
                }
            }
            if (!parsed) {
                modeEditor.classList.add('has-error');
                if (errorEl) {
                    errorEl.textContent = '请求头需为有效的 JSON 对象，无法切换到键值对模式';
                    errorEl.classList.add('is-visible');
                }
                return { handled: true, dirty: false };
            }
            if (rowsContainer) rowsContainer.innerHTML = renderHeaderRowsFromObject(parsed);
            modeEditor.dataset.mode = 'fields';
            modeEditor.classList.remove('has-error');
            if (errorEl) {
                errorEl.textContent = '';
                errorEl.classList.remove('is-visible');
            }
            syncHeadersModeUI(modeEditor);
            return { handled: true, dirty: false };
        }

        if (action === 'format-json') {
            var textarea = root.querySelector('#' + target.dataset.target);
            if (!textarea) return { handled: true, dirty: false };
            var path = textarea.dataset.jsonField;
            var formatted = null;
            try {
                var parsedJson = JSON.parse(textarea.value);
                if (!U.isPlainObject(parsedJson)) throw new Error('not object');
                formatted = JSON.stringify(parsedJson, null, 2);
            } catch (error) {
                formatted = null;
            }
            var jsonError = path ? root.querySelector('[data-error-for="' + path + '"]') : null;
            if (formatted === null) {
                if (jsonError) {
                    jsonError.textContent = 'JSON 格式有误，无法格式化';
                    jsonError.classList.add('is-visible');
                }
                return { handled: true, dirty: false };
            }
            textarea.value = formatted;
            if (jsonError) {
                jsonError.textContent = '';
                jsonError.classList.remove('is-visible');
            }
            syncLive(root);
            return { handled: true, dirty: true };
        }

        if (action === 'insert-var') {
            var insertTarget = root.querySelector('#' + target.dataset.insertTarget);
            if (!insertTarget) return { handled: true, dirty: false };
            var token = target.dataset.var || '';
            var start = typeof insertTarget.selectionStart === 'number' ? insertTarget.selectionStart : insertTarget.value.length;
            var end = typeof insertTarget.selectionEnd === 'number' ? insertTarget.selectionEnd : insertTarget.value.length;
            insertTarget.value = insertTarget.value.slice(0, start) + token + insertTarget.value.slice(end);
            var cursor = start + token.length;
            insertTarget.focus();
            if (typeof insertTarget.setSelectionRange === 'function') {
                insertTarget.setSelectionRange(cursor, cursor);
            }
            syncLive(root);
            return { handled: true, dirty: true };
        }

        if (action === 'edit-custom-json') {
            var customRadio = root.querySelector('input[data-config="generic_webhook.style"][value="custom"]');
            if (customRadio) customRadio.checked = true;
            syncUI(root);
            var bodyArea = root.querySelector('[data-json-field="generic_webhook.body"]');
            if (bodyArea) bodyArea.focus();
            return { handled: true, dirty: true };
        }

        if (action === 'clear-secret') {
            var secretInput = root.querySelector('#' + target.dataset.secretTarget);
            if (!secretInput) return { handled: true, dirty: false };
            secretInput.dataset.cleared = 'true';
            secretInput.dataset.masked = 'false';
            secretInput.value = '';
            secretInput.placeholder = '';
            target.textContent = '已清除';
            target.disabled = true;
            var secretField = secretInput.closest('.field');
            if (secretField) {
                var badge = secretField.querySelector('[data-secret-badge]');
                if (badge) badge.textContent = '已清除';
            }
            secretInput.focus();
            return { handled: true, dirty: true };
        }

        if (action === 'condition-node') {
            var monitorKey = target.dataset.monitor;
            var checkbox = root.querySelector('input[data-monitor="' + monitorKey + '"]');
            if (checkbox) {
                checkbox.checked = !checkbox.checked;
                if (checkbox.checked) openCardFor(checkbox);
                syncUI(root);
            }
            return { handled: true, dirty: true };
        }

        return { handled: true, dirty: false };
    }

    function handleKeydown(event, root) {
        var target = event.target;
        if (!target || !target.classList || !target.classList.contains('tag-entry')) {
            return { handled: false, dirty: false };
        }
        if (event.key === 'Enter' || event.key === ',' || event.key === '，') {
            event.preventDefault();
            var editor = target.closest('.tag-editor');
            if (!editor) return { handled: true, dirty: false };
            var changed = commitTagEntries(editor);
            return { handled: true, dirty: changed };
        }
        if (event.key === 'Backspace' && target.value === '') {
            var chipEditor = target.closest('.tag-editor');
            var chips = chipEditor ? chipEditor.querySelectorAll('.tag-chip') : [];
            if (chips.length) {
                event.preventDefault();
                chips[chips.length - 1].remove();
                return { handled: true, dirty: true };
            }
        }
        return { handled: false, dirty: false };
    }

    function handleInput(event, root) {
        var target = event.target;
        if (target && target.dataset && target.dataset.masked === 'true' && target.value !== '') {
            target.dataset.cleared = 'false';
        }
        if (target && target.id === 'taskNameInput') {
            var projectInput = root.querySelector('[data-config="monitor.project_name"]');
            if (projectInput && typeof moduleState.lastTaskName === 'string') {
                if (!projectInput.value || projectInput.value === moduleState.lastTaskName) {
                    projectInput.value = target.value;
                }
            }
        }
        syncLive(root);
        return { handled: true, dirty: true };
    }

    function handleChange(event, root) {
        var target = event.target;
        if (!target) return { handled: false, dirty: false };
        if (target.matches && target.matches('input[data-monitor], input[data-channel]') && target.checked) {
            openCardFor(target);
        }
        syncUI(root);
        return { handled: true, dirty: true };
    }

    var moduleState = {
        lastTaskName: '',
        openCards: {}
    };

    function setLastTaskName(name) {
        moduleState.lastTaskName = text(name);
    }

    function getStyleLabel(style) {
        if (style === 'markdown') return '官方 Bot · Markdown';
        if (style === 'text') return '普通用户 · 简洁文本';
        return '自定义 JSON';
    }

    global.TaskNyaForm = {
        CONDITION_MODES: CONDITION_MODES,
        MONITOR_DEFS: MONITOR_DEFS,
        PRESETS: PRESETS,
        createDefaultConfig: createDefaultConfig,
        createConfigFromPreset: createConfigFromPreset,
        getPreset: getPreset,
        normalizeConfig: normalizeConfig,
        getTaskSource: getTaskSource,
        renderConfig: renderConfig,
        renderNotifications: renderNotifications,
        syncUI: syncUI,
        syncLive: syncLive,
        read: read,
        showIssues: showIssues,
        handleClick: handleClick,
        handleKeydown: handleKeydown,
        handleInput: handleInput,
        handleChange: handleChange,
        setLastTaskName: setLastTaskName,
        getStyleLabel: getStyleLabel
    };
})(window);
