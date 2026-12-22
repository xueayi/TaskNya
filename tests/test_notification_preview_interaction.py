# -*- coding: utf-8 -*-
"""通知预览布局与测试推送交互的独立前端测试。"""

import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def run_node(script, *args):
    if not NODE:
        pytest.skip("需要 Node.js 执行前端交互测试")
    result = subprocess.run(
        [NODE, "-", str(ROOT), *args],
        input=script,
        text=True,
        capture_output=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    return result.stdout


def test_style_choices_and_single_preview_are_adjacent():
    script = r"""
const fs = require('fs');
const vm = require('vm');
const root = process.argv[2];
const context = { window: null, console, document: {}, navigator: {} };
context.window = context;
vm.createContext(context);
vm.runInContext(fs.readFileSync(root + '/app/static/js/tasks-utils.js', 'utf8'), context);
vm.runInContext(fs.readFileSync(root + '/app/static/js/tasks-form.js', 'utf8'), context);
const F = context.TaskNyaForm;
const config = F.createDefaultConfig('测试任务');
const container = { innerHTML: '' };
F.renderNotifications(container, config, { openCards: { 'channel-body-generic_webhook': true } });
const html = container.innerHTML;
const labels = ['普通用户 · 简洁文本', '官方 Bot · Markdown', '自定义 JSON', '样式只改变排版，发送账号由接收端决定。'];
for (const label of labels) {
  if (!html.includes(label)) throw new Error('missing style label: ' + label);
}
if ((html.match(/id="previewPanel"/g) || []).length !== 1) throw new Error('preview panel duplicated');
if ((html.match(/id="previewBody"/g) || []).length !== 1) throw new Error('preview body duplicated');
const styleIndex = html.indexOf('data-config="generic_webhook.style"');
const previewIndex = html.indexOf('id="previewPanel"');
const optionsIndex = html.indexOf('data-config="generic_webhook.max_items"');
if (!(styleIndex >= 0 && previewIndex > styleIndex && previewIndex < optionsIndex)) {
  throw new Error('preview is not adjacent to style selection');
}
for (const channel of ['generic_webhook', 'webhook', 'wecom', 'email']) {
  if (!html.includes('data-action="test-notification" data-channel="' + channel + '"')) {
    throw new Error('missing test button for ' + channel);
  }
}
if ((html.match(/ 测试推送<\/button>/g) || []).length !== 4) {
  throw new Error('expected four test push buttons');
}
if (F.getStyleLabel('text') !== '普通用户 · 简洁文本' ||
    F.getStyleLabel('markdown') !== '官方 Bot · Markdown' ||
    F.getStyleLabel('custom') !== '自定义 JSON') {
  throw new Error('style labels mismatch');
}
console.log('render ok');
"""
    assert "render ok" in run_node(script)


def test_render_markdown_links_and_rejects_unsafe_urls():
    script = r"""
const fs = require('fs');
const vm = require('vm');
const root = process.argv[2];
const context = { window: null, console, document: {}, navigator: {} };
context.window = context;
vm.createContext(context);
vm.runInContext(fs.readFileSync(root + '/app/static/js/tasks-utils.js', 'utf8'), context);
vm.runInContext(fs.readFileSync(root + '/app/static/js/tasks-form.js', 'utf8'), context);
const render = context.TaskNyaUtils.renderMarkdown;

const markdown = [
  '# 标题 [文档](https://example.com/docs)',
  '',
  '- 列表项 <https://example.com/a?x=1&y=2>',
  '',
  '> 引用 [维基](https://en.wikipedia.org/wiki/Foo_(bar))',
  '',
  '[点击](javascript:alert(1))',
  '<javascript:alert(1)>',
  '[注入](https://example.com/" onclick="alert(1))',
  '',
  '```',
  '<script>alert(1)</script> [x](https://example.com/code)',
  '```'
].join('\n');
const html = render(markdown);

function mustInclude(fragment, label) {
  if (!html.includes(fragment)) throw new Error('missing ' + label + ': ' + html);
}
function mustNotInclude(fragment, label) {
  if (html.includes(fragment)) throw new Error('unexpected ' + label + ': ' + html);
}

mustInclude(
  '<h2>标题 <a href="https://example.com/docs" target="_blank" rel="noopener noreferrer">文档</a></h2>',
  'heading link'
);
mustInclude(
  '<li>列表项 <a href="https://example.com/a?x=1&amp;y=2" target="_blank" rel="noopener noreferrer">' +
  'https://example.com/a?x=1&amp;y=2</a></li>',
  'autolink'
);
mustInclude(
  '<blockquote>引用 <a href="https://en.wikipedia.org/wiki/Foo_(bar)" target="_blank" ' +
  'rel="noopener noreferrer">维基</a></blockquote>',
  'balanced parentheses'
);
mustInclude(
  '<pre class="md-code"><code>&lt;script&gt;alert(1)&lt;/script&gt; [x](https://example.com/code)</code></pre>',
  'code block'
);
mustNotInclude('href="javascript:', 'javascript href');
mustNotInclude('href="data:', 'data href');
mustInclude('&lt;javascript:alert(1)&gt;', 'escaped javascript text');
mustInclude('[点击](javascript:alert(1))', 'unsafe markdown left as text');

const anchors = html.match(/<a\b[^>]*>/g) || [];
if (anchors.length !== 3) throw new Error('unexpected anchor count: ' + anchors.length + ' ' + html);
for (const anchor of anchors) {
  if (!/href="https?:\/\//i.test(anchor)) throw new Error('non-http anchor: ' + anchor);
  if (/\son\w+\s*=/i.test(anchor)) throw new Error('event handler in anchor: ' + anchor);
  if (anchor.includes('javascript:') || anchor.includes('data:')) {
    throw new Error('unsafe anchor: ' + anchor);
  }
}

const config = context.TaskNyaForm.createDefaultConfig('默认任务');
const defaultBody = JSON.parse(config.generic_webhook.body);
if (defaultBody.content.includes('example.com')) {
  throw new Error('default body must not inject an example link into notifications');
}
const formHtml = (() => {
  const container = { innerHTML: '' };
  context.TaskNyaForm.renderNotifications(container, config, { openCards: { 'channel-body-generic_webhook': true } });
  return container.innerHTML;
})();
if (!formHtml.includes('[标签](https://...)') || !formHtml.includes('&lt;https://...&gt;')) {
  throw new Error('notification help missing Markdown link syntax');
}
console.log('markdown ok');
"""
    assert "markdown ok" in run_node(script)


def test_test_notification_confirm_request_and_duplicate_guard():
    script = r"""
const fs = require('fs');
const vm = require('vm');
const root = process.argv[2];
const status = { textContent: '', hidden: true, className: '' };
const form = { contains: () => true };
const makeButton = (channel, label) => ({
  dataset: { action: 'test-notification', channel, channelLabel: label },
  disabled: false,
  attributes: {},
  classList: { toggle() {} },
  setAttribute(key, value) { this.attributes[key] = value; },
  removeAttribute(key) { delete this.attributes[key]; },
  closest() { return this; }
});
const buttons = [
  makeButton('generic_webhook', '通用 Webhook'),
  makeButton('webhook', '飞书机器人'),
  makeButton('wecom', '企业微信'),
  makeButton('email', '邮件通知')
];
const byChannel = Object.fromEntries(buttons.map(button => [button.dataset.channel, button]));
const calls = [];
const toasts = [];
const confirmCalls = [];
let confirmResult = true;
let fetchResult = { status: 'success', message: '飞书机器人测试发送成功' };
const document = {
  readyState: 'loading',
  addEventListener() {},
  getElementById(id) {
    if (id === 'taskForm') return form;
    if (id === 'testNotifyStatus') return status;
    return null;
  },
  querySelectorAll(selector) {
    return selector.includes('test-notification') ? buttons : [];
  },
  querySelector(selector) {
    const match = selector.match(/data-channel="([^"]+)"/);
    return match ? byChannel[match[1]] || null : null;
  },
  body: { classList: { add() {}, remove() {}, toggle() {} } },
  documentElement: { setAttribute() {}, getAttribute() { return 'light'; } }
};
const U = {
  escapeHtml: value => String(value == null ? '' : value),
  escapeAttr: value => String(value == null ? '' : value),
  icon: () => '',
  toast: (message, options) => toasts.push({ message, options }),
  confirmModal: options => {
    confirmCalls.push(options);
    return Promise.resolve(confirmResult);
  }
};
const currentConfig = {
  monitor: { project_name: '测试任务', check_interval: 60 },
  generic_webhook: { style: 'markdown', url: 'https://hook.example.invalid/send' },
  webhook: { url: 'https://feishu.example.invalid/hook' }
};
const F = {
  handleClick: () => ({ handled: false, dirty: false }),
  read: () => ({ config: currentConfig })
};
const windowObj = {
  TaskNyaUtils: U,
  TaskNyaForm: F,
  addEventListener() {},
  localStorage: { getItem: () => null, setItem() {} },
  navigator: {},
  matchMedia: null
};
const context = {
  window: windowObj,
  document,
  console,
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  fetch: (url, init) => {
    calls.push({ url, init });
    return Promise.resolve({
      ok: true,
      status: 200,
      text: () => Promise.resolve(JSON.stringify(fetchResult))
    });
  }
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(root + '/app/static/js/tasks.js', 'utf8'), context);
const tasks = windowObj.TaskNyaTasks;
tasks.state.selectedId = 'task-42';
tasks.state.baseConfig = { monitor: {} };
tasks.state.tab = 'notify';

const wait = () => new Promise(resolve => setTimeout(resolve, 0));

(async () => {
  const first = tasks.testNotification('webhook');
  const second = tasks.testNotification('webhook');
  if (!buttons.every(button => button.disabled)) throw new Error('buttons not locked while confirming');
  await Promise.all([first, second]);
  await wait();
  if (confirmCalls.length !== 1) throw new Error('duplicate confirm dialog');
  const confirmText = JSON.stringify(confirmCalls[0]);
  for (const phrase of ['真实发送当前表单', '不保存', '不触发监控', '飞书机器人']) {
    if (!confirmText.includes(phrase)) throw new Error('confirm missing: ' + phrase);
  }
  if (calls.length !== 1) throw new Error('duplicate fetch: ' + calls.length);
  if (calls[0].url !== '/api/tasks/task-42/test-notification/webhook') throw new Error('bad url: ' + calls[0].url);
  if (calls[0].init.method !== 'POST') throw new Error('bad method');
  if (calls[0].init.body !== JSON.stringify({ config: currentConfig })) throw new Error('bad body');
  if (toasts.length !== 1 || toasts[0].message !== fetchResult.message) throw new Error('bad success toast');
  if (status.textContent !== fetchResult.message || status.className !== 'preview-test-status is-success') {
    throw new Error('bad success status');
  }
  if (buttons.some(button => button.disabled)) throw new Error('buttons not re-enabled');
  if (byChannel.webhook.attributes['aria-busy']) throw new Error('aria-busy not cleared');

  confirmResult = false;
  await tasks.testNotification('email');
  await wait();
  if (calls.length !== 1) throw new Error('cancelled test still sent');
  if (buttons.some(button => button.disabled)) throw new Error('buttons locked after cancel');

  confirmResult = true;
  fetchResult = { status: 'error', message: '企业微信测试失败: 缺少必要配置' };
  await tasks.testNotification('wecom');
  await wait();
  if (calls.length !== 2 || calls[1].url !== '/api/tasks/task-42/test-notification/wecom') {
    throw new Error('bad error request');
  }
  if (toasts[toasts.length - 1].message !== fetchResult.message) throw new Error('bad error toast');
  if (status.textContent !== fetchResult.message || status.className !== 'preview-test-status is-error') {
    throw new Error('bad error status');
  }
  if (!buttons.every(button => !button.disabled)) throw new Error('buttons remain locked after error');
  console.log('interaction ok');
})().catch(error => {
  console.error(error.stack || error);
  process.exit(1);
});
"""
    assert "interaction ok" in run_node(script)
