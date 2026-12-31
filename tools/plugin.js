/* 挂在 Strata 聊天页上的小插件，由入口转发层注入。
 *
 * 做两件页面本身没有的事：
 * 一、显示模型发来的提问表单（问题来自 ask-mcp 这个 MCP 工具，答案写回同一个目录）。
 * 二、盯住流式响应，回答因为长度上限被截断时，在页面上说一句。
 *
 * 不碰页面原有代码：只在文档里插一个浮层，另把 fetch 包一层看流。
 */
(function () {
  "use strict";
  const BASE = "/__x";
  const POLL_MS = 1500;
  let plugCache = null;          // 最近一次拿到的插件清单，换语言时拿它重画（插件名来自服务端）
  let plugHost = null;

  // ---------- 中英双语：跟着页面自己的语言设置（StrataI18n 那个全局） ----------
  const TX = {
    zh: {
      "ap.title": "外观", "ap.scope": "这个浏览器",
      "ap.light": "浅色", "ap.dark": "暗色", "ap.auto": "跟随系统",
      "ap.native": "原生", "ap.paper": "纸感", "ap.purple": "紫色", "src.count": "网上找到 {n} 条",
      "ap.hint": "跟随系统时，系统换深浅会跟着换；纸感与紫色都各有浅暗两套",
      "ap.modeLabel": "外观：明暗", "ap.styleLabel": "外观：风格",
      "sp.title": "系统提示词", "sp.scope": "这台机器，所有客户端都算",
      "dg.title": "危险模式", "dg.scope": "这台机器",
      "dg.toggle": "不再逐条确认", "dg.toggleHint": "直接执行危险命令而非询问。",
      "dg.toggleLabel": "危险模式开关",
      "pl.title": "插件", "pl.scope": "这台机器，所有客户端都算",
      "pl.allOff": "一键关闭全部插件",
      "pl.allOffLabel": "一键关闭全部插件",
      "pl.unreadable": "读不到插件清单，转发层可能没起来",
      "jump.aria": "回到最新，并保持在底部",
      "em.toggle": "过滤回复中的 emoji",
      "em.toggleHint": "只过滤助手回复里的 emoji，关掉还原",
      "em.toggleLabel": "过滤回复中的 emoji",
      "sp.toggle": "启用覆盖",
      "sp.toggleLabel": "系统提示词覆盖", "sp.placeholder": "在这里编辑系统提示词",
      "sp.save": "保存提示词", "sp.saved": "已开，下一条请求生效",
      "sp.savedOff": "已关，下一条请求恢复默认", "sp.failed": "没保存成功，转发层可能没起来",
      "sp.unreadable": "读不到设置",
      "sp.note": "请点击此处保存以存储提示词。",
      "sp.presetNone": "默认",
      "ask.placeholder": "或者自己写一个答案", "ask.skip": "跳过", "ask.submit": "回答",
      "toast.truncated": "回答到了长度上限，后面的内容被截断了。",
      "leak.note": "（模型把一次工具调用写成了正文，这一轮没有真正执行，已收起）",
      "sel.enter": "多选会话", "sel.exit": "退出多选（Esc）", "sel.pinned": "置顶",
      "sel.count": "选中 {n} 个会话", "sel.none": "还没选会话",
      "sel.pin": "置顶", "sel.unpin": "取消置顶", "sel.save": "下载", "sel.del": "删除",
      "sel.confirmTitle": "删除 {n} 个会话？",
      "sel.confirmOne": "删除这个会话？",
      "sel.confirmText": "从这台浏览器的会话列表里删掉，删了就找不回来。",
      "sel.cancel": "取消", "sel.confirm": "删除",
      "sel.saved": "下载了 {n} 个会话", "sel.deleted": "删掉了 {n} 个会话",
      "sel.tip": "长按这个按钮（或 Shift+点击）还是导入会话",
      "brand.title": "Strata on GitHub / 项目主页",
      "brand.desc": "这个聊天页出自的项目：它是什么、改了什么、怎么用，都在这个页面上。点开在新标签里看。",
      "tr.title": "翻译与语言清理", "tr.scope": "这个浏览器",
      "tr.toggle": "展开思考时自动翻译", "tr.toggleHint": "内容发给所选翻译服务",
      "tr.toggleLabel": "思考过程自动翻译",
      "tr.mix": "清理正文中的外语混杂", "tr.mixHint": "本地模型清理，只改显示", 
      "tr.mixLabel": "正文混合语言清理",
      "tr.provider": "翻译服务", "tr.target": "思考翻译目标语言", "tr.auto": "跟随界面语言",
      "tr.viewOriginal": "查看原文", "tr.viewTranslation": "查看译文",
      "tr.translating": "翻译中", "tr.failed": "翻译失败，保留原文", "tr.retry": "重试",
    },
    en: {
      "ap.title": "Appearance", "ap.scope": "this browser",
      "ap.light": "Light", "ap.dark": "Dark", "ap.auto": "Follow system",
      "ap.native": "Default", "ap.paper": "Paper", "ap.purple": "Violet", "src.count": "{n} results",
      "ap.hint": "On Follow system it changes with the OS; Paper and Violet each have a light and a dark set",
      "ap.modeLabel": "Appearance: light or dark", "ap.styleLabel": "Appearance: style",
      "sp.title": "System prompt", "sp.scope": "this machine, every client",
      "dg.title": "Danger mode", "dg.scope": "this machine",
      "dg.toggle": "Skip the per-command question", "dg.toggleHint": "Run dangerous commands without asking.",
      "dg.toggleLabel": "Danger mode",
      "pl.title": "Plugins", "pl.scope": "this machine, every client",
      "pl.allOff": "Turn off all plugins",
      "pl.allOffLabel": "Turn off all plugins",
      "pl.unreadable": "the plugin list could not be read; the proxy may be down",
      "jump.aria": "Jump to the latest and stay at the bottom",
      "em.toggle": "Strip emoji from replies",
      "em.toggleHint": "Answer text only; off restores it",
      "em.toggleLabel": "Strip emoji from replies",
      "sp.toggle": "Override",
      "sp.toggleLabel": "System prompt override", "sp.placeholder": "Edit the system prompt here",
      "sp.save": "Save prompt", "sp.saved": "On, applies to the next request",
      "sp.savedOff": "Off, back to the default", "sp.failed": "Not saved, the proxy may be down",
      "sp.unreadable": "Cannot read the settings",
      "sp.note": "Click here to save the prompt.",
      "sp.presetNone": "Default",
      "ask.placeholder": "Or write your own answer", "ask.skip": "Skip", "ask.submit": "Answer",
      "toast.truncated": "The answer reached the length limit and was cut.",
      "leak.note": "(the model wrote a tool call as text; it never ran, and it is hidden here)",
      "sel.enter": "Select chats", "sel.exit": "Exit selection (Esc)", "sel.pinned": "Pinned",
      "sel.count": "{n} selected", "sel.none": "Nothing selected yet",
      "sel.pin": "Pin", "sel.unpin": "Unpin", "sel.save": "Save", "sel.del": "Delete",
      "sel.confirmTitle": "Delete {n} chats?",
      "sel.confirmOne": "Delete this chat?",
      "sel.confirmText": "They go out of this browser's chat list for good.",
      "sel.cancel": "Cancel", "sel.confirm": "Delete",
      "sel.saved": "Saved {n} chats", "sel.deleted": "Deleted {n} chats",
      "sel.tip": "Hold this button (or Shift+click) to import a chat as before",
      "brand.title": "Strata on GitHub / project home",
      "brand.desc": "The project this chat page comes from: what it is, what changed and how to use it. Opens in a new tab.",
      "tr.title": "Translation & language cleanup", "tr.scope": "this browser",
      "tr.toggle": "Translate thinking when expanded", "tr.toggleHint": "Text goes to selected service",
      "tr.toggleLabel": "Automatic thinking translation",
      "tr.mix": "Clean mixed languages in answers", "tr.mixHint": "Local model, display only",
      "tr.mixLabel": "Clean mixed languages in answers",
      "tr.provider": "Service", "tr.target": "Thinking target language", "tr.auto": "Page language",
      "tr.viewOriginal": "Show original", "tr.viewTranslation": "Show translation",
      "tr.translating": "Translating", "tr.failed": "Translation failed; showing the original", "tr.retry": "Retry",
    },
  };
  const PRESET_EN = { "工作助手.txt": "Assistant", "悉尼.txt": "Sydney" };

  function presetTitle(id, fallback) {
    if (id === "none") return t("sp.presetNone");
    if (curLang() === "en") return PRESET_EN[id] || String(fallback || id).replace(/\.txt$/, "");
    return fallback || String(id).replace(/\.txt$/, "");
  }

  function refreshPresetNames() {
    const sel = document.getElementById("sx-sp-preset");
    if (!sel) return;
    for (let i = 0; i < sel.options.length; i++) {
      setText(sel.options[i], presetTitle(sel.options[i].value, sel.options[i].dataset.title));
    }
  }

  function curLang() {
    try { return (window.StrataI18n && window.StrataI18n.lang) || "en"; } catch (e) { return "en"; }
  }

  function t(key, vars) {
    const table = TX[curLang()] || TX.en;
    let text = table[key];
    if (text === undefined) text = TX.en[key] !== undefined ? TX.en[key] : key;
    if (vars) text = String(text).replace(/\{(\w+)\}/g, (m, k) => (k in vars ? vars[k] : m));
    return text;
  }

  // ---------- 写入前先比一次值 ----------
  // 每 2 秒的心跳会把这些地方再走一遍，值没变就不该碰 DOM：一次多余的 setAttribute 就产生一条
  // 变更记录，还会让浏览器重算样式、重画（<use>.href 尤其，重写一次 sprite 就要重新解析一遍）。
  function setAttr(el, k, v) {
    if (!el) return false;
    const s = String(v == null ? "" : v);
    if (el.getAttribute(k) === s) return false;
    el.setAttribute(k, s);
    return true;
  }
  function setProp(el, k, v) {
    if (!el || el[k] === v) return false;
    el[k] = v;
    return true;
  }
  function setText(el, v) {
    if (!el) return false;
    const s = String(v == null ? "" : v);
    if (el.textContent === s) return false;
    el.textContent = s;
    return true;
  }
  function setDisabled(el, v) {
    if (!el) return false;
    const b = !!v;
    if (el.disabled === b) return false;
    el.disabled = b;
    return true;
  }
  // classList.remove 在类本来就不存在时也会重写 class 属性（Chrome 实测会产生一条变更记录），先问一句
  function dropClass(el, c) { if (el && el.classList.contains(c)) el.classList.remove(c); }

  // 给元素打上 i18n 的键，之后跟着页面语言变（新建时写一次文字，之后交给 applyLang 比对）
  function markText(el, key, vars) {
    el.dataset.sx = key;
    if (vars) el.dataset.sxVars = JSON.stringify(vars);
    setText(el, t(key, vars));
    return el;
  }

  function mark(el, key, vars) { return markText(el, key, vars); }

  function applyLang() {
    document.querySelectorAll("[data-sx]").forEach((el) => {
      let vars = null;
      try { vars = el.dataset.sxVars ? JSON.parse(el.dataset.sxVars) : null; } catch (e) { vars = null; }
      setText(el, t(el.dataset.sx, vars));
    });
    document.querySelectorAll("[data-sx-ph]").forEach((el) => { setProp(el, "placeholder", t(el.dataset.sxPh)); });
    document.querySelectorAll("[data-sx-label]").forEach((el) => { setAttr(el, "aria-label", t(el.dataset.sxLabel)); });
    if (typeof refreshPresetNames === "function") refreshPresetNames();
    repaintPluginNames();          // 插件名与一句说明来自服务端，换语言时一起换
    postLang();                    // 本机那半（computer-mcp 的屏幕牌子）也跟着换
    cotReconcile();                // 目标语言跟着界面走时，旧译文要重算
  }

  // 把页面语言写进本机：转发层落成 ui-lang.json，computer-mcp 读它决定牌子上写中文还是英文。
  // 只在真的变了才发，换语言和启动各一次。
  let sentLang = null;
  function postLang() {
    const lang = curLang() === "en" ? "en" : "zh";
    if (lang === sentLang) return;
    sentLang = lang;
    fetch(BASE + "/lang", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lang: lang }),
    }).catch(() => { sentLang = null; });   // 转发层不在就下次再试
  }

  function watchLang() {
    if (document.getElementById("sx-lang-watch")) return;
    const mo = new MutationObserver(applyLang);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });
  }

  // ---------- 样式 ----------
  const css = `
  .sx-ask { position: fixed; left: 50%; bottom: 18px; transform: translateX(-50%);
    width: min(620px, calc(100vw - 24px)); max-height: 70vh; overflow: auto; z-index: 90;
    border-radius: 14px; padding: 16px 18px; box-shadow: 0 12px 40px rgba(0,0,0,.22);
    font: 14px/1.5 var(--st-font, system-ui), "Microsoft YaHei", sans-serif;
    background: var(--st-surface, #fff); color: var(--st-ink, #1c1c1c);
    border: 1px solid var(--st-line, rgba(0,0,0,.12)); }
  .sx-ask[data-dark="1"] { background: #23211f; color: #ece7e1; border-color: rgba(255,255,255,.14); }
  .sx-ask h4 { margin: 0 0 2px; font-size: 12px; letter-spacing: .08em; text-transform: uppercase; opacity: .62; }
  .sx-ask .q { margin: 10px 0 8px; font-weight: 600; }
  .sx-ask .q:first-of-type { margin-top: 4px; }
  .sx-ask .opts { display: grid; gap: 6px; }
  .sx-ask button.opt { text-align: left; padding: 8px 11px; border-radius: 9px; cursor: pointer;
    background: var(--st-surface-2, rgba(0,0,0,.03)); border: 1px solid var(--st-line, rgba(0,0,0,.12));
    color: inherit; font: inherit; }
  .sx-ask[data-dark="1"] button.opt { background: rgba(255,255,255,.04); border-color: rgba(255,255,255,.14); }
  .sx-ask button.opt span { display: block; font-size: 12px; opacity: .66; margin-top: 2px; }
  .sx-ask button.opt[aria-pressed="true"] { border-color: var(--st-accent, #2f8f5b);
    background: var(--st-accent-tint, rgba(47,143,91,.14)); }
  .sx-ask input.free { width: 100%; margin-top: 6px; padding: 7px 10px; border-radius: 9px;
    border: 1px solid rgba(0,0,0,.16); background: transparent; color: inherit; font: inherit; }
  .sx-ask[data-dark="1"] input.free { border-color: rgba(255,255,255,.18); }
  .sx-ask .row { display: flex; gap: 8px; justify-content: flex-end; margin-top: 14px; }
  .sx-ask .row button { padding: 7px 14px; border-radius: 9px; cursor: pointer; font: inherit;
    border: 1px solid rgba(0,0,0,.16); background: transparent; color: inherit; }
  .sx-ask .row button.go { background: var(--st-accent, #2f8f5b); border-color: var(--st-accent, #2f8f5b);
    color: var(--st-accent-ink, #fff); }
  .sx-ask .row button:disabled { opacity: .45; cursor: default; }
  .sx-leak { display: inline-block; padding: 2px 8px; border-radius: 6px; font-size: 12px;
    color: var(--st-muted, #6b6259); background: var(--st-surface-2, rgba(128,128,128,.12)); font-style: italic; }

  /* 消息下的动作按钮：重答、改答、回退都收成圆形图标钮 */
  .history-actions > .st-btn.sx-ico-btn {
    width: 30px; height: 30px; padding: 0; border-radius: var(--st-r-pill);
    display: inline-flex; align-items: center; justify-content: center; }
  .history-actions > .st-btn.sx-ico-btn .st-icon { width: 15px; height: 15px; }

  /* 输入框：空着时收成一行胶囊，图标全留在这一行里；有字就展开成原样 */
  .st-composer { position: relative;
    transition: padding .18s var(--st-ease, ease), border-radius .18s var(--st-ease, ease); }
  /* 启动那一首帧不演过渡：首帧之前插件已经把紧凑样式贴上了，再过渡就成了「先宽后胶囊」的抳一下 */
  html.sx-boot .st-composer { transition: none !important; }
  .st-composer.sx-compact { padding: 6px 8px; border-radius: 9999px; }
  /* 9+9 的上下内边距 + 24px 行高正好 42px：空着时内容盒刚好装下一行，scrollHeight 不会多出 2px */
  /* 左边留给工具条的图标：8 的内缩 + 附件 30 + 4 的间隙 + 新建 30 = 72，86 够再让开一点 */
  .st-composer.sx-compact textarea {
    height: 42px !important; min-height: 42px !important;
    padding: 9px 56px 9px 86px !important; }
  .st-composer.sx-compact .st-composer__bar {
    position: absolute; left: 8px; right: 10px; top: 50%; transform: translateY(-50%);
    padding: 0; gap: 4px; align-items: center; pointer-events: none; }
  .st-composer.sx-compact .st-composer__bar > * { pointer-events: auto; }
  .st-composer.sx-compact .st-composer__bar > .spacer { pointer-events: none; }
  .st-composer.sx-compact .composer-hint { display: none; }
  .st-composer.sx-compact .st-composer__bar > .st-btn--icon {
    width: 30px; height: 30px; min-width: 30px; padding: 0; border: 0; background: transparent;
    border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; }
  .st-composer.sx-compact .st-btn--send { width: 38px; height: 38px; border-radius: 9999px; }
  .st-composer.sx-compact #stop-btn { width: auto; padding: 0 10px; }
  /* 输入框左下角的下载入口收掉。页面自己的导出函数还在（hideExport 把它存进 window.sxExportChat），只是不给按钮 */
  #export-btn { display: none !important; }
  /* 会话列表开着时「新建」是隐藏的，工具条里只剩附件：左边再收窄一档，免得空出一条 */
  .st-composer.sx-compact:has(#new-btn[hidden]) textarea { padding-left: 50px !important; }
  /* 窄屏放不下三个图标，只留附件，其余收起 */
  @media (max-width: 560px) {
    .st-composer.sx-compact #new-btn, .st-composer.sx-compact #export-btn { display: none; }
    .st-composer.sx-compact textarea { padding-left: 50px !important; }
  }

  /* 顶栏不再放状态胶囊，状态与模型开关都去 Monitor 看 */
  .st-header #pill { display: none; }
  .state-card__head #unload-btn { margin-left: auto; }

  /* 页签只留图标：侧栏开着就沉到底部，侧栏整个关掉就落到左下角一条窄轨上 */
  .st-tabs .st-tab span[data-i18n] { display: none; }
  .st-tabs .st-tab .st-icon { display: inline-flex !important; }
  .st-tabs .st-tab { padding: 0 10px; gap: 0; }
  #sidebar .st-tabs { margin-top: auto; align-self: stretch; }
  #sidebar[data-open="false"] .st-tabs {
    flex-direction: column; gap: 6px; padding: 0; background: transparent; border: 0; }
  #sx-tabrail .st-tabs { flex-direction: column; gap: 6px; padding: 0; }
  #sidebar[data-open="false"] .st-tabs .st-tab,
  #sx-tabrail .st-tabs .st-tab { width: 100%; height: 44px; justify-content: center; }
  /* 页签落到左侧一条空栏里，Monitor 与 About 的正文向右让开这条栏 */
  #sx-tabrail { position: fixed; left: 0; top: 60px; bottom: 0; width: 64px; z-index: 30;
    display: none; flex-direction: column; align-items: center; justify-content: flex-end;
    padding-bottom: 20px; pointer-events: none; }
  #sx-tabrail .st-tabs { pointer-events: auto; background: transparent; border: 0; box-shadow: none; }
  /* 页签在页头与窄轨之间搬家：位置走 FLIP（见 placeTabs），这里只让底色的出现/消失淡进去 */
  @media (prefers-reduced-motion: no-preference) {
    .st-tabs { transition: background-color 180ms var(--st-ease, ease),
      border-color 180ms var(--st-ease, ease), box-shadow 180ms var(--st-ease, ease); }
  }
  .monitor, .about { padding-left: 76px; }

  /* Chat 设置那颗从输入框工具条搬进页签条：跟着页签容器走，横着竖着都像条里的一格 */
  #sampling-btn { height: 36px; min-width: 36px; padding: 0 10px; gap: 0; border: 0; box-shadow: none;
    background: transparent; color: var(--st-ink-muted); border-radius: 10px; }
  #sampling-btn:hover { background: var(--st-surface); color: var(--st-ink); }
  #sampling-btn .chat-settings-label, #sampling-btn .chat-settings-short { display: none; }
  #sidebar[data-open="false"] .st-tabs #sampling-btn,
  #sx-tabrail .st-tabs #sampling-btn { width: 100%; min-width: 0; height: 44px; padding: 0; }   /* min-width 归零，齿轮中心才和页签图标对齐 */

  /* 页头的品牌链接换成 About 里的一张卡片：整张可点，箭头在右上 */
  .about .sx-brand { position: relative; text-decoration: none; color: var(--st-ink); cursor: pointer; }
  .about .sx-brand:hover { border-color: var(--st-accent); }
  .about .sx-brand:hover .card-title, .about .sx-brand:hover .sx-brand__go { color: var(--st-accent-text); }
  .about .sx-brand__go { position: absolute; right: 16px; top: 14px; color: var(--st-ink-muted);
    font-size: 16px; line-height: 1; }

  /* ---------- 侧栏多选：点 #sidebar-import 进入，行向右让一小步，右侧一颗勾选圆 ---------- */
  /* 位移只存一个可过渡的值：行的位移与列表右侧留白读同一个数，永远同步；
     两边各演一段过渡会在中途连点时会错位 8px，量出横向滚动条 */
  @property --sx-slide { syntax: "<length>"; inherits: true; initial-value: 0px; }
  #sidebar { --sx-shift: 34px; --sx-slide: 0px;
    transition: --sx-slide 200ms var(--st-ease, ease); }
  #sidebar .chat-item {
    position: relative; transform: translateX(var(--sx-slide));
    transition: background-color var(--st-dur, 160ms) var(--st-ease, ease); }
  #sidebar.sx-multi { --sx-slide: var(--sx-shift); }
  #sidebar-list { padding-right: var(--sx-slide); }
  #sidebar.sx-multi .chat-item .chat-item__actions { display: none; }   /* 不留位置，标题才不被抖窄 */
  #sidebar.sx-multi .chat-item.sx-on { background: var(--st-accent-tint); }
  #sidebar.sx-multi .chat-item.sx-on .chat-item__title { color: var(--st-ink); }
  /* 行向右让开，勾选圆落在让出来的左侧空档里，并且从左往右长出来（跟行的位移同向） */
  .sx-pick { position: absolute; left: calc(2px - var(--sx-shift)); top: 50%; margin-top: -11px; width: 22px; height: 22px;
    border-radius: var(--st-r-pill, 9999px); border: 1.5px solid var(--st-line); background: var(--st-surface);
    display: inline-flex; align-items: center; justify-content: center; pointer-events: none;
    opacity: 0; transform: translateX(-8px) scale(.5);
    transition: opacity 140ms var(--st-ease, ease), transform 200ms cubic-bezier(.34, 1.56, .64, 1),
      background-color 140ms, border-color 140ms; }
  #sidebar.sx-multi .sx-pick { opacity: 1; transform: translateX(0) scale(1); }
  .sx-pick .st-icon { width: 14px; height: 14px; color: var(--st-accent-ink); opacity: 0; transition: opacity 120ms; }
  .chat-item.sx-on > .sx-pick { background: var(--st-accent); border-color: var(--st-accent); }
  .chat-item.sx-on > .sx-pick .st-icon { opacity: 1; }
  .sx-pinmark { flex: none; display: inline-flex; align-items: center; color: var(--st-accent); }
  .sx-pinmark .st-icon { width: 13px; height: 13px; transform: rotate(-90deg); }
  .sidebar-group.sx-pin-head { color: var(--st-accent-text); }
  #sx-selbar { display: none; flex-direction: column; gap: 6px; align-self: stretch; }
  #sx-selbar[data-on="1"] { display: flex; }
  /* 侧栏收成一条窄轨的时候不占位（行本身也看不见） */
  #sidebar[data-open="false"] #sx-selbar { display: none; }
  /* 侧栏收成窄轨时多选没用：勾选圆也不留 */
  #sidebar[data-open="false"] .sx-pick { display: none; }
  /* 窄轨里点了也没用，整颗多选按钮直接不出现 */
  #sidebar[data-open="false"] [data-sx-role="multiselect"] { display: none !important; }
  #sx-selbar .sx-selbar__count { font-size: var(--st-fs-xs, 11px); color: var(--st-ink-muted); padding: 0 2px; }
  #sx-selbar .sx-selbar__row { display: flex; gap: 4px; }
  #sx-selbar .st-btn { flex: 1 1 0; min-width: 0; height: 32px; padding: 0 6px; gap: 4px;
    border-radius: var(--st-r-sm, 8px); font-size: var(--st-fs-xs, 11px); white-space: nowrap; }
  #sx-selbar .st-btn .st-icon { width: 14px; height: 14px; }
  #sx-selbar .st-btn[disabled] { opacity: .4; }
  #sidebar.sx-multi [data-sx-role="multiselect"] { color: var(--st-accent-text); background: var(--st-accent-tint); }
  @media (prefers-reduced-motion: reduce) { #sidebar, #sidebar .chat-item, #sidebar-list, .sx-pick, .st-tabs { transition: none; } }
  /* 删除前的确认 */
  #sx-confirm { position: fixed; inset: 0; z-index: 96; display: grid; place-items: center;
    background: rgba(10, 14, 20, .34);
    font: 14px/1.5 var(--st-font, system-ui), "Microsoft YaHei", sans-serif; }
  #sx-confirm .sx-confirm__card { width: min(360px, calc(100vw - 32px)); background: var(--st-surface);
    color: var(--st-ink); border-radius: var(--st-r-md, 14px); padding: 16px 18px 12px;
    box-shadow: var(--st-sh-pop, 0 10px 40px rgba(0,0,0,.18)); }
  #sx-confirm .sx-confirm__title { margin: 0 0 6px; font-weight: var(--st-fw-bold, 700); }
  #sx-confirm .sx-confirm__text { margin: 0; color: var(--st-ink-muted); font-size: var(--st-fs-sm, 13px); }
  #sx-confirm .sx-confirm__row { display: flex; justify-content: flex-end; gap: 8px; margin-top: 14px; }
  #sx-confirm .st-btn { height: 34px; padding: 0 14px; border-radius: var(--st-r-sm, 8px); }

  /* 检索结果画成来源卡：编号、标题、摘要，原始文本折在下面 */
  .sx-src { margin: 8px 0 2px; border: 1px solid var(--st-line); border-radius: var(--st-r-md);
    background: var(--st-surface-2); overflow: hidden; }
  .sx-src__head { display: flex; align-items: center; gap: 8px; padding: 8px 12px; cursor: pointer;
    font-size: var(--st-fs-sm); color: var(--st-ink-soft); user-select: none; }
  .sx-src__head .n { color: var(--st-accent-text); font-weight: 600; }
  .sx-src__head .q { color: var(--st-ink-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sx-src__head .ch { margin-left: auto; transition: transform .15s var(--st-ease, ease); }
  .sx-src[data-open="1"] .sx-src__head .ch { transform: rotate(180deg); }
  .sx-src__list { display: none; border-top: 1px solid var(--st-line); padding: 6px 12px 10px; }
  .sx-src[data-open="1"] .sx-src__list { display: block; }
  .sx-src__item { display: flex; gap: 8px; padding: 6px 0; }
  .sx-src__item .no { flex: none; width: 18px; height: 18px; border-radius: 50%; font-size: 11px;
    display: inline-flex; align-items: center; justify-content: center;
    background: var(--st-accent-tint); color: var(--st-accent-text); font-variant-numeric: tabular-nums; }
  .sx-src__item a { color: var(--st-accent-text); text-decoration: none; font-size: var(--st-fs-sm); }
  .sx-src__item a:hover { text-decoration: underline; }
  .sx-src__item .sn { display: block; color: var(--st-ink-muted); font-size: var(--st-fs-xs); margin-top: 2px; }
  [data-sx-hidden="1"] { display: none; }

  .sx-toast { position: fixed; left: 50%; bottom: 18px; transform: translateX(-50%); z-index: 89;
    padding: 8px 14px; border-radius: 10px; font: 13px/1.4 system-ui, "Microsoft YaHei", sans-serif;
    background: #7a4a12; color: #fff8ec; box-shadow: 0 8px 24px rgba(0,0,0,.2); }

  /* 思考过程翻译：展开的思考正文上方的工具条 */
  .sx-tr-bar { display: flex; align-items: center; gap: 8px; padding: 0 0 6px; flex-wrap: wrap; }
  .sx-tr-bar [hidden] { display: none !important; }
  .sx-tr-chip { display: inline-flex; align-items: center; gap: 4px; min-height: 26px; padding: 0 10px;
    border: 0; border-radius: 999px; cursor: pointer; font: 500 12.5px/1.2 var(--st-font, system-ui);
    color: var(--st-ink-soft, #666); background: color-mix(in srgb, var(--st-ink, #000) 7%, transparent); }
  .sx-tr-chip:hover { background: color-mix(in srgb, var(--st-ink, #000) 12%, transparent); }
  .sx-tr-spin { width: 12px; height: 12px; border-radius: 50%; border: 1.6px solid var(--st-line, #ccc);
    border-top-color: var(--st-ink-muted, #999); animation: sx-tr-spin .8s linear infinite; }
  @keyframes sx-tr-spin { to { transform: rotate(360deg); } }
  .sx-tr-fail { font-size: 12px; color: var(--st-danger-text, #b44); }
  `;

  // 纸感：只覆盖 tokens.css 里已有的变量，外加代码块顶部那条硬编码的浅灰
  const appearanceCss = `
  /*SX_APPEARANCE_START*/
  .seg.sx-seg-2 { grid-template-columns: repeat(2, 1fr); }

  /* 页面里几处写死的颜色，跟纸感不同源，这里换成暖色 */
  html[data-style="paper"] .st-btn--primary {
    box-shadow: 0 6px 16px rgba(168,98,63,.24), inset 0 1px 0 rgba(255,255,255,.18); }
  html[data-style="paper"] .scrim { background: rgba(58,44,32,.20); }

  /* 纸感 浅色：米白底、暖褐文字、铜色强调 */
  html[data-style="paper"] {
    --st-bg: #f4f2e8;
    --st-surface: #fbf9f2;
    --st-surface-2: #efece0;
    --st-line: #d3cab4;
    --st-line-soft: #e6e1d1;
    --st-ink: #2b2622;
    --st-ink-soft: #453d35;
    --st-ink-muted: #6b6259;
    --st-icon: #4a423a;
    --st-accent: #a8623f;
    --st-accent-hover: #96553a;
    --st-accent-ink: #fffaf3;
    --st-accent-tint: #f6e7de;
    --st-accent-text: #8f5136;
    --st-focus: #8f5136;
    --st-info: #3c6f8c; --st-info-tint: #e9f0f3; --st-info-text: #2f5b73;
    --st-warn: #a87718; --st-warn-tint: #f8efdb; --st-warn-text: #7a5406;
    --st-danger: #9d3f37; --st-danger-tint: #f6e6e1; --st-danger-text: #7d2f28;
    --st-code-bg: #efece2;
    --st-code-ink: #332d27;
    --st-sh-card: 0 1px 2px rgba(60,50,40,.05), 0 10px 24px -18px rgba(60,50,40,.28);
    --st-sh-bar: 0 12px 28px -18px rgba(60,50,40,.3), 0 2px 6px rgba(60,50,40,.06);
    --st-sh-pop: 0 16px 44px -18px rgba(60,50,40,.34), 0 1px 3px rgba(60,50,40,.08);
    color-scheme: light;
  }
  /* 纹理只用两层很淡的径向渐变，不加载图片 */
  /* 纸纹：一层颗粒，叠在内容之上但不吃点击 */
  html[data-style="paper"] body::after {
    content: ""; position: fixed; inset: 0; pointer-events: none; z-index: 60;
    background-image: url("data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 width=%27180%27 height=%27180%27%3E%3Cfilter id=%27n%27%3E%3CfeTurbulence type=%27fractalNoise%27 baseFrequency=%270.9%27 numOctaves=%273%27 stitchTiles=%27stitch%27/%3E%3CfeColorMatrix type=%27saturate%27 values=%270%27/%3E%3C/filter%3E%3Crect width=%27180%27 height=%27180%27 filter=%27url(%23n)%27 opacity=%270.45%27/%3E%3C/svg%3E");
    background-size: 180px 180px; mix-blend-mode: multiply; opacity: .55; }
  html[data-style="paper"][data-theme="dark"] body::after {
    mix-blend-mode: soft-light; opacity: .7; }
  /* 大标题换衬线，别让最显眼的那行还是通用无衬线 */
  html[data-style="paper"] .chat-empty__title,
  html[data-style="paper"] .st-drawer__title {
    font-family: Georgia, "Times New Roman", "Songti SC", "Noto Serif SC", serif;
    letter-spacing: 0; }
  /* 选中的标签别做成浮起的卡片，纸面上压一块平色更对路 */
  html[data-style="paper"] .st-tab[aria-selected="true"] {
    background: #f1ecdd; box-shadow: none; border: 1px solid var(--st-line); }
  html[data-style="paper"][data-theme="dark"] .st-tab[aria-selected="true"] {
    background: #2e2820; border-color: #3f382d; }
  html[data-style="paper"] body {
    background-image: radial-gradient(120% 80% at 12% -10%, rgba(178,106,69,.06), transparent 60%),
                      radial-gradient(90% 70% at 100% 0%, rgba(120,140,93,.05), transparent 55%);
    background-attachment: fixed;
  }
  html[data-style="paper"] .card-title,
  html[data-style="paper"] .drawer-group__title,
  html[data-style="paper"] .st-header__brand,
  html[data-style="paper"] .st-bubble h1,
  html[data-style="paper"] .st-bubble h2,
  html[data-style="paper"] .st-bubble h3 {
    font-family: Georgia, "Times New Roman", "Songti SC", "Noto Serif SC", serif;
  }
  html[data-style="paper"] .st-code__head { color: #6b6259; border-bottom-color: rgba(60,50,40,.12); }
  html[data-style="paper"] .st-code .st-btn--icon { color: #6b6259; }
  html[data-style="paper"] .st-code .st-btn--icon:hover { background: rgba(60,50,40,.08); color: #2b2622; }
  html[data-style="paper"] .st-code .st-btn--icon[aria-pressed="true"] { background: rgba(60,50,40,.12); color: #2b2622; }

  /* 纸感 暗色：暖黑底、米色文字、同一支铜色，自己配一套 */
  html[data-style="paper"][data-theme="dark"] {
    --st-bg: #1b1815;
    --st-surface: #232019;
    --st-surface-2: #2b2721;
    --st-line: #3b352d;
    --st-line-soft: #312c25;
    --st-ink: #f0e9dc;
    --st-ink-soft: #ddd3c2;
    --st-ink-muted: #a89d8b;
    --st-icon: #ddd3c2;
    --st-accent: #d98a5f;
    --st-accent-hover: #e8a179;
    --st-accent-ink: #221a12;
    --st-accent-tint: rgba(217,138,95,.14);
    --st-accent-text: #e8a179;
    --st-focus: #d98a5f;
    --st-info: #7fb6d4; --st-info-tint: rgba(127,182,212,.14); --st-info-text: #a3cee4;
    --st-warn: #dfb05c; --st-warn-tint: rgba(223,176,92,.14); --st-warn-text: #ecc883;
    --st-danger: #e28274; --st-danger-tint: rgba(226,130,116,.14); --st-danger-text: #f0a89c;
    --st-code-bg: #151310;
    --st-code-ink: #ece4d6;
    --st-sh-card: 0 1px 2px rgba(0,0,0,.5);
    --st-sh-bar: 0 12px 32px rgba(0,0,0,.5), 0 2px 6px rgba(0,0,0,.4);
    --st-sh-pop: 0 16px 48px rgba(0,0,0,.6), 0 1px 3px rgba(0,0,0,.45);
    color-scheme: dark;
  }
  html[data-style="paper"][data-theme="dark"] body {
    background-image: radial-gradient(120% 80% at 12% -10%, rgba(217,138,95,.08), transparent 60%),
                      radial-gradient(90% 70% at 100% 0%, rgba(120,140,93,.06), transparent 55%);
  }
  html[data-style="paper"][data-theme="dark"] .st-metric__spark .speed-prefill,
  html[data-style="paper"][data-theme="dark"] .ctx-seg--read,
  html[data-style="paper"][data-theme="dark"] .ctx-key--read {
    color: var(--st-accent-text); stroke: var(--st-accent-text); background: var(--st-accent-text); }
  html[data-style="paper"][data-theme="dark"] .st-code__head { color: #a89d8b; border-bottom-color: rgba(240,233,220,.1); }
  html[data-style="paper"][data-theme="dark"] .st-code .st-btn--icon { color: #a89d8b; }
  html[data-style="paper"][data-theme="dark"] .st-code .st-btn--icon:hover { background: rgba(240,233,220,.08); color: #f0e9dc; }
  html[data-style="paper"][data-theme="dark"] .st-code .st-btn--icon[aria-pressed="true"] { background: rgba(240,233,220,.12); color: #f0e9dc; }

  /* 紫色：照 9B 那套必应式配色，浅暗各一套 */
  html[data-style="purple"] {
    --st-font: "Segoe UI", "Microsoft YaHei", "Noto Sans SC", system-ui, sans-serif;
    --st-bg: #f7f5fb;
    --st-surface: #ffffff;
    --st-surface-2: #f9f9f9;
    --st-line: #ececec;
    --st-line-soft: #f3f1f7;
    --st-ink: #222222;
    --st-ink-soft: #333333;
    --st-ink-muted: #666666;
    --st-icon: #444444;
    --st-accent: #6b2d8c;
    --st-accent-hover: #7a3aa3;
    --st-accent-ink: #ffffff;
    --st-accent-tint: rgba(107,45,140,.07);
    --st-accent-text: #6b2d8c;
    --st-focus: #7a3aa3;
    --st-info: #3d6fd0; --st-info-tint: #e9eefb; --st-info-text: #2f5699;
    --st-warn: #c78a0a; --st-warn-tint: #fdf3dd; --st-warn-text: #8a6406;
    --st-danger: #d13b3b; --st-danger-tint: #fbe9e9; --st-danger-text: #a32a2a;
    --st-code-bg: #241d2b; --st-code-ink: #f2ecf7;
    --st-sh-card: 0 1px 2px rgba(80,40,100,.05), 0 10px 24px -18px rgba(80,40,100,.22);
    --st-sh-bar: 0 12px 28px -18px rgba(80,40,100,.24), 0 2px 6px rgba(80,40,100,.06);
    --st-sh-pop: 0 16px 44px -18px rgba(80,40,100,.28), 0 1px 3px rgba(80,40,100,.08);
    color-scheme: light;
  }
  html[data-style="purple"] body {
    background-image: linear-gradient(180deg, #f4ecf8 0%, #f7f5fb 42%, #eef1f8 100%);
    background-attachment: fixed;
  }
  html[data-style="purple"] .st-btn--primary {
    box-shadow: 0 6px 16px rgba(107,45,140,.24), inset 0 1px 0 rgba(255,255,255,.18); }
  /* 气泡比方圆更圆一点、右下角收窄，跟 9B 那种胶囊手感对齐 */
  html[data-style="purple"] .st-bubble { border-radius: 18px; }
  html[data-style="purple"] .st-msg--user .st-bubble { border-bottom-right-radius: 4px; }
  html[data-style="purple"] .st-msg--assistant .st-bubble {
    border-bottom-left-radius: 4px; box-shadow: 0 1px 4px rgba(80,40,100,.07); }

  html[data-style="purple"][data-theme="dark"] {
    --st-bg: #17121d;
    --st-surface: #201927;
    --st-surface-2: #291f32;
    --st-line: #3a2f47;
    --st-line-soft: #312840;
    --st-ink: #f2ecf7;
    --st-ink-soft: #d8cfe2;
    --st-ink-muted: #a294b0;
    --st-icon: #d8cfe2;
    --st-accent: #b07ad0;
    --st-accent-hover: #c390e0;
    --st-accent-ink: #1d1026;
    --st-accent-tint: rgba(176,122,208,.16);
    --st-accent-text: #c89fe4;
    --st-focus: #b07ad0;
    --st-info: #7fa6f0; --st-info-tint: rgba(127,166,240,.14); --st-info-text: #a6c1f7;
    --st-warn: #e0b45c; --st-warn-tint: rgba(224,180,92,.14); --st-warn-text: #eecb86;
    --st-danger: #e2686d; --st-danger-tint: rgba(226,104,109,.14); --st-danger-text: #ef9a9e;
    --st-code-bg: #120d18; --st-code-ink: #f0eaf5;
    --st-sh-card: 0 1px 2px rgba(0,0,0,.45);
    --st-sh-bar: 0 12px 32px rgba(0,0,0,.5), 0 2px 6px rgba(0,0,0,.4);
    --st-sh-pop: 0 16px 48px rgba(0,0,0,.6), 0 1px 3px rgba(0,0,0,.45);
    color-scheme: dark;
  }
  html[data-style="purple"][data-theme="dark"] body {
    background-image: linear-gradient(180deg, #1b1424 0%, #17121d 45%, #131018 100%);
  }


  /* ---------- 窄屏：页头整个不要，侧栏做覆盖层，Chat 列表改成一颗悬浮按钮 ---------- */
  /* 断点跟页面自己切侧栏用的一样（chats-ui.js：<=760 时侧栏默认收起），这边写成常量 + 媒体查询对开 */
  /* 桌面也不再保留顶栏：它只剩页签（插件搬走）、状态灯与主题按钮，后两者按用户要求一并去掉 */
  .st-header { display: none !important; }
  #sx-fab { display: none; }
  @media (max-width: 760px) {
    .st-header { display: none !important; }   /* 顶栏整体不要：品牌已进 About 卡片，页签由插件搬走，状态灯与主题按钮都不再需要 */
    /* 侧栏不再占地：收起时整个人挪到左边外面，展开时滑回来盖住内容 */
    #sidebar { transition: --sx-slide 200ms var(--st-ease, ease), left 200ms var(--st-ease, ease); }
    #sidebar[data-open="false"] { position: absolute; left: -284px; top: 0; bottom: 0; width: 260px;
      box-shadow: none; pointer-events: none; visibility: hidden;
      transition: --sx-slide 200ms var(--st-ease, ease), left 200ms var(--st-ease, ease),
        visibility 0s linear 200ms; }
    #sidebar[data-open="true"] { visibility: visible;
      transition: --sx-slide 200ms var(--st-ease, ease), left 200ms var(--st-ease, ease), visibility 0s; }
    .view--chat { overflow: hidden; }
    /* 页签改成顶上一条横栏（页头没了就换这条顶着）：页签靠右，左边 60px 留给悬浮按钮。
       栏是不透明的，正文从栏下面开始，滚上去的内容被它盖住，不会有一列图标压在字上。 */
    #sx-tabrail { top: 0; left: 0; right: 0; bottom: auto; width: auto;
      box-sizing: border-box; height: calc(52px + env(safe-area-inset-top, 0px));
      padding: env(safe-area-inset-top, 0px) 8px 0 60px;
      flex-direction: row; align-items: center; justify-content: flex-end;
      background: var(--st-surface); border-bottom: 1px solid var(--st-line); }
    #sx-tabrail .st-tabs { flex-direction: row; gap: 4px; padding: 3px;
      background: var(--st-surface-2); border: 1px solid var(--st-line);
      border-radius: var(--st-r-md, 14px); box-shadow: none; }
    #sx-tabrail .st-tabs .st-tab,
    #sx-tabrail .st-tabs #sampling-btn { width: 38px; height: 38px; padding: 0; }
    .view--chat .chat-scroll { padding-top: calc(52px + env(safe-area-inset-top, 0px)); }
    .monitor, .about { padding-left: 16px; padding-top: calc(60px + env(safe-area-inset-top, 0px)); }
    /* 悬浮的列表按钮：压在顶栏左端，离输入框与发送键都远 */
    #sx-fab { display: flex; position: fixed; z-index: 45;
      top: calc(env(safe-area-inset-top, 0px) + 4px);
      left: calc(env(safe-area-inset-left, 0px) + 8px); }
    #sx-fab #sidebar-toggle { width: 44px; height: 44px; padding: 0; border-radius: var(--st-r-pill, 9999px);
      background: var(--st-surface); border: 1px solid var(--st-line); color: var(--st-ink);
      box-shadow: var(--st-sh-pop, 0 8px 24px rgba(0, 0, 0, .18)); }
    #sx-fab #sidebar-toggle .st-icon { width: 20px; height: 20px; transform: rotate(90deg); }
    #sx-fab #sidebar-toggle[aria-expanded="false"] .st-icon { transform: rotate(-90deg); }
    /* 按钮搬出侧栏头了，标题让开它 */
    #sidebar .sidebar-head { padding-left: 44px; }
  }
  /*SX_APPEARANCE_END*/
  `;

  function injectStyle() {
    if (document.getElementById("sx-style")) return;      // 注两次就是两份样式、两套监听
    const style = document.createElement("style");
    style.id = "sx-style";
    style.textContent = css;
    document.head.appendChild(style);
    const paper = document.createElement("style");
    paper.textContent = appearanceCss;
    document.head.appendChild(paper);
  }

  function isDark() {
    const t = document.documentElement.dataset.theme;
    if (t === "dark") return true;
    if (t === "light") return false;
    return matchMedia("(prefers-color-scheme: dark)").matches;
  }

  function toast(text, ms) {
    const el = document.createElement("div");
    el.className = "sx-toast";
    el.textContent = text;
    document.body.appendChild(el);
    setTimeout(() => el.remove(), ms || 12000);
  }

  // ---------- 提问表单 ----------
  let shownId = null;
  let panel = null;

  // 表单里的 * _en 是英文镜像字段：页面语言是英文就用它，缺了回落基础字段（服务端不一定给）
  function field(obj, key) {
    const en = obj ? obj[key + "_en"] : null;
    return (curLang() === "en" && en) ? en : (obj ? obj[key] : "");
  }

  function closePanel() {
    if (panel) { panel.remove(); panel = null; }
    shownId = null;
  }

  function openPanel(data) {
    if (panel) panel.remove();
    panel = document.createElement("div");
    panel.className = "sx-ask";
    panel.dataset.dark = isDark() ? "1" : "0";
    const picks = new Map();

    (data.questions || []).forEach((q, qi) => {
      const header = field(q, "header");
      if (header) {
        const h = document.createElement("h4");
        h.textContent = header;
        panel.appendChild(h);
      }
      const label = document.createElement("div");
      label.className = "q";
      label.textContent = field(q, "question");
      panel.appendChild(label);

      const opts = document.createElement("div");
      opts.className = "opts";
      picks.set(qi, []);
      (q.options || []).forEach((opt) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "opt";
        b.setAttribute("aria-pressed", "false");
        b.textContent = field(opt, "label");
        const desc = field(opt, "description");
        if (desc) {
          const d = document.createElement("span");
          d.textContent = desc;
          b.appendChild(d);
        }
        // 回传给服务端的一律是基础 label，不跟语言走（服务端按它判断点了哪个）
        b.addEventListener("click", () => {
          const cur = picks.get(qi);
          if (q.multi) {
            const at = cur.indexOf(opt.label);
            if (at >= 0) cur.splice(at, 1); else cur.push(opt.label);
            b.setAttribute("aria-pressed", cur.includes(opt.label) ? "true" : "false");
          } else {
            picks.set(qi, [opt.label]);
            opts.querySelectorAll("button.opt").forEach((o) => o.setAttribute("aria-pressed", "false"));
            b.setAttribute("aria-pressed", "true");
          }
          refresh();
        });
        opts.appendChild(b);
      });
      panel.appendChild(opts);

      const free = document.createElement("input");
      free.className = "free";
      free.type = "text";
      free.placeholder = t("ask.placeholder"); free.dataset.sxPh = "ask.placeholder";
      free.addEventListener("input", () => {
        const v = free.value.trim();
        if (v) { picks.set(qi, [v]); opts.querySelectorAll("button.opt").forEach((o) => o.setAttribute("aria-pressed", "false")); }
        else picks.set(qi, []);
        refresh();
      });
      panel.appendChild(free);
    });

    const row = document.createElement("div");
    row.className = "row";
    const skip = document.createElement("button");
    skip.type = "button";
    mark(skip, "ask.skip");
    skip.addEventListener("click", () => submit(data.id, {}, true));
    const go = document.createElement("button");
    go.type = "button";
    go.className = "go";
    mark(go, "ask.submit");
    go.addEventListener("click", () => {
      const answers = {};
      picks.forEach((v, k) => { if (v.length) answers[String(k)] = v; });
      submit(data.id, answers, false);
    });
    row.appendChild(skip);
    row.appendChild(go);
    panel.appendChild(row);
    document.body.appendChild(panel);

    function refresh() {
      const all = (data.questions || []).every((_, i) => (picks.get(i) || []).length > 0);
      go.disabled = !all;
    }
    refresh();
  }

  function submit(id, answers, skipped) {
    fetch(BASE + "/ask/answer", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: id, answers: answers, skip: skipped }),
    }).catch(() => {});
    const p = panel;
    closePanel();
    if (p) p.remove();
  }

  async function pollAsk() {
    try {
      const r = await fetch(BASE + "/ask/pending", { cache: "no-store" });
      if (!r.ok) return;
      const data = await r.json();
      if (data && data.id) {
        if (data.id !== shownId) { shownId = data.id; openPanel(data); }
      } else if (shownId && !panel) {
        shownId = null;
      }
    } catch (e) { /* 转发层不在就安静待着 */ }
  }

  // ---------- 截断提示 ----------
  function watchStream(clone) {
    const reader = clone.body && clone.body.getReader ? clone.body.getReader() : null;
    if (!reader) return;
    const decoder = new TextDecoder("utf-8", { stream: true });
    let buffer = "";
    let seen = false;
    (function pump() {
      reader.read().then(({ done, value }) => {
        if (value) {
          buffer += decoder.decode(value, { stream: true });
          if (!seen && /"finish_reason"\s*:\s*"length"/.test(buffer)) {
            seen = true;
            toast(t("toast.truncated"));
          }
          const at = buffer.lastIndexOf("\n");
          if (at > 0) buffer = buffer.slice(at);
        }
        if (done) return;
        pump();
      }).catch(() => {});
    })();
  }

  function wrapFetch() {
    const original = window.fetch;
    window.fetch = function (input, init) {
      const url = typeof input === "string" ? input : (input && input.url) || "";
      return original.apply(this, arguments).then((res) => {
        try {
          if (res && res.ok && /\/v1\/chat\/completions([?#]|$)/.test(url) && res.body) {
            watchStream(res.clone());
          }
        } catch (e) { /* 看不了流就不看 */ }
        return res;
      });
    };
  }

  // ---------- 外观：明暗与纸感（也挂进设置抽屉） ----------
  const MODE_KEY = "sx.mode";              // light / dark / auto
  const STYLE_KEY = "sx.style";            // native / paper / purple
  const PAGE_THEME_KEY = "strata.theme";   // 页面自己用的键，页头那个按钮读写它

  let apMode = "auto";
  let apStyle = "native";
  let systemWatch = null;                  // 跟随系统时挂着的 change 处理

  function readPref(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }
  function writePref(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* 隐私窗口不让写，这次会话照常生效 */ }
  }
  function dropPref(key) {
    try { localStorage.removeItem(key); } catch (e) { /* 同上 */ }
  }

  function systemDark() {
    try { return matchMedia("(prefers-color-scheme: dark)").matches; } catch (e) { return false; }
  }

  // 只改 data-theme 和页头几处状态，不碰存储；存不存由调用的那一边决定
  function paintTheme(t) {
    if (document.documentElement.dataset.theme === t) return;   // 同值不写，省得一串监听白跑
    if (typeof window.setTheme === "function") {
      try { window.setTheme(t, false); return; }               // 页面自己会顺带刷新图标与代码预览
      catch (e) { /* 借不到就自己来 */ }
    }
    document.documentElement.dataset.theme = t;
    const icon = document.getElementById("theme-icon");
    if (icon) {
      const href = icon.getAttribute("href") || "";
      if (/#i-(sun|moon)$/.test(href)) {
        icon.setAttribute("href", href.replace(/#i-(sun|moon)$/, t === "dark" ? "#i-sun" : "#i-moon"));
      }
    }
    const toggle = document.getElementById("dark-toggle");
    if (toggle) toggle.setAttribute("aria-checked", t === "dark" ? "true" : "false");
  }

  function startSystemWatch() {
    if (systemWatch) return;
    let mq = null;
    try { mq = matchMedia("(prefers-color-scheme: dark)"); } catch (e) { return; }
    systemWatch = function (e) {
      if (apMode !== "auto") return;                 // 切成手选了就不再跟
      const t = e.matches ? "dark" : "light";
      writePref(PAGE_THEME_KEY, t);                  // 让监控页和别的标签页看到的是具体值
      paintTheme(t);
    };
    systemWatch.mq = mq;
    mq.addEventListener("change", systemWatch);
  }

  function stopSystemWatch() {
    if (!systemWatch) return;
    try { systemWatch.mq.removeEventListener("change", systemWatch); } catch (e) { /* 摘不掉也不影响 */ }
    systemWatch = null;
  }

  function paintSeg(seg, value) {
    if (!seg) return;
    const items = seg.querySelectorAll("button[role='radio']");
    for (let i = 0; i < items.length; i++) {
      items[i].setAttribute("aria-checked", items[i].dataset.v === value ? "true" : "false");
    }
  }

  function syncSeg() {
    paintSeg(document.getElementById("sx-ap-mode"), apMode);
    paintSeg(document.getElementById("sx-ap-style"), apStyle);
  }

  // 人选了明暗
  function pickMode(mode) {
    apMode = (mode === "light" || mode === "dark") ? mode : "auto";
    writePref(MODE_KEY, apMode);
    stopSystemWatch();
    if (apMode === "auto") {
      const t = systemDark() ? "dark" : "light";
      writePref(PAGE_THEME_KEY, t);                 // 写具体值，监控页与别的标签页不会读到空的
      paintTheme(t);
      startSystemWatch();
    } else {
      writePref(PAGE_THEME_KEY, apMode);            // 跟页头按钮存同一个值
      paintTheme(apMode);
    }
    syncSeg();
  }

  // 人选了风格
  function pickStyle(style) {
    apStyle = ["paper", "purple"].includes(style) ? style : "native";
    writePref(STYLE_KEY, apStyle);
    if (apStyle === "native") document.documentElement.removeAttribute("data-style");
    else document.documentElement.dataset.style = apStyle;
    syncSeg();
  }

  // 页头按钮改过 data-theme 之后，分段控件跟着变；这里只同步界面，绝不再设一次主题
  function watchPageTheme() {
    if (document.getElementById("sx-theme-watch")) return;   // 只挂一次
    const mo = new MutationObserver(() => {
      const t = document.documentElement.dataset.theme;
      const systemNow = systemDark() ? "dark" : "light";
      if (apMode === "auto" && t === systemNow) { syncSeg(); return; }   // 自己跟出来的变化，模式不变
      if (t === "light" || t === "dark") {                    // 页头按钮点的，转成手选
        apMode = t;
        writePref(MODE_KEY, t);
        stopSystemWatch();
      }
      syncSeg();
    });
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }

  function segButton(value, text) {
    const b = document.createElement("button");
    b.type = "button";
    b.setAttribute("role", "radio");
    b.setAttribute("aria-checked", "false");
    b.dataset.v = value;
    b.textContent = text;
    return b;
  }

  function mountAppearanceField() {
    if (document.getElementById("sx-ap-field")) return;   // 挂上过就不再动它
    const drawer = document.getElementById("drawer");
    const body = drawer && drawer.querySelector(".st-drawer__body");
    if (!body) return;
    const anchor = document.getElementById("sx-sp-field") || body.querySelector(".drawer-actions");

    const field = document.createElement("div");
    field.className = "st-field";
    field.id = "sx-ap-field";

    const label = document.createElement("div");
    label.className = "st-label";
    const title = document.createElement("span");
    mark(title, "ap.title");
    const scope = document.createElement("span");
    scope.className = "muted small";
    mark(scope, "ap.scope");
    label.appendChild(title);
    label.appendChild(scope);
    field.appendChild(label);

    const modeSeg = document.createElement("div");
    modeSeg.className = "seg seg--3";
    modeSeg.id = "sx-ap-mode";
    modeSeg.setAttribute("role", "radiogroup");
    modeSeg.setAttribute("aria-label", t("ap.modeLabel"));
    modeSeg.dataset.sxLabel = "ap.modeLabel";
    [["light", "ap.light"], ["dark", "ap.dark"], ["auto", "ap.auto"]].forEach((p) => {
      modeSeg.appendChild(mark(segButton(p[0], ""), p[1]));
    });
    modeSeg.addEventListener("click", (e) => {
      const b = e.target && e.target.closest ? e.target.closest("button[role='radio']") : null;
      if (b) pickMode(b.dataset.v);
    });
    field.appendChild(modeSeg);

    const styleSeg = document.createElement("div");
    styleSeg.className = "seg seg--3";
    styleSeg.id = "sx-ap-style";
    styleSeg.setAttribute("role", "radiogroup");
    styleSeg.setAttribute("aria-label", t("ap.styleLabel"));
    styleSeg.dataset.sxLabel = "ap.styleLabel";
    [["native", "ap.native"], ["paper", "ap.paper"], ["purple", "ap.purple"]].forEach((p) => {
      styleSeg.appendChild(mark(segButton(p[0], ""), p[1]));
    });
    styleSeg.addEventListener("click", (e) => {
      const b = e.target && e.target.closest ? e.target.closest("button[role='radio']") : null;
      if (b) pickStyle(b.dataset.v);
    });
    field.appendChild(styleSeg);

    const hint = document.createElement("span");
    hint.className = "muted small";
    mark(hint, "ap.hint");
    field.appendChild(hint);

    body.insertBefore(field, anchor || null);
    syncSeg();
  }

  // 开场：把存下来的外观接上。没存过就只跟着页头显示，不动主题
  function bootAppearance() {
    // 只在调试截图时用：地址里带 sxtheme 就临时套上，不写进浏览器存档
    try {
      const forced = new URLSearchParams(location.search).get("sxtheme");
      if (forced === "dark" || forced === "light") {
        document.documentElement.dataset.theme = forced;
        const segB = document.querySelector("#sx-ap-mode button[data-v='" + forced + "']");
        if (segB) segB.setAttribute("aria-checked", "true");
      }
    } catch (e) {}
    watchPageTheme();
    let stylePref = readPref(STYLE_KEY);
    try {                                   // 地址里带的预览值只在本次会话有效，重载也认
      const tmp = sessionStorage.getItem("sx.style.tmp");
      if (tmp === "paper" || tmp === "purple" || tmp === "native") stylePref = tmp;
    } catch (e) {}
    if (stylePref === "paper" || stylePref === "purple") {
      apStyle = stylePref;
      document.documentElement.dataset.style = apStyle;
    }
    const mode = readPref(MODE_KEY);
    if (mode === "light" || mode === "dark" || mode === "auto") {
      pickMode(mode);
      const pageSaved = readPref(PAGE_THEME_KEY);
      if (mode === "auto") writePref(PAGE_THEME_KEY, systemDark() ? "dark" : "light");
      else if (pageSaved !== mode) writePref(PAGE_THEME_KEY, mode);   // 两边对齐，页头图标才对
    } else {
      const pageSaved = readPref(PAGE_THEME_KEY);
      apMode = (pageSaved === "light" || pageSaved === "dark") ? pageSaved : "auto";
      if (apMode === "auto") startSystemWatch();
    }
    syncSeg();
  }

  // ---------- 系统提示词（挂进页面的设置抽屉） ----------
  let spMounted = false;
  let spState = { enabled: false, preset: "none", presets: [], workRoot: "" };


  function mountDangerField() {
    if (document.getElementById("sx-dg-field")) return;
    const drawer = document.getElementById("drawer");
    const body = drawer && drawer.querySelector(".st-drawer__body");
    if (!body) return;
    const actions = body.querySelector(".drawer-actions");

    const field = document.createElement("div");
    field.className = "st-field";
    field.id = "sx-dg-field";

    const label = document.createElement("div");
    label.className = "st-label";
    mark(label, "dg.title");
    const scope = document.createElement("span");
    scope.className = "muted small";
    scope.textContent = " ";
    mark(scope, "dg.scope");
    label.appendChild(scope);
    field.appendChild(label);

    const row = document.createElement("div");
    row.className = "toggle-row";
    const wrap = document.createElement("span");
    const ttl = document.createElement("span");
    mark(ttl, "dg.toggle");
    const hint = document.createElement("span");
    hint.className = "muted small";
    mark(hint, "dg.toggleHint");
    wrap.appendChild(ttl);
    wrap.appendChild(document.createElement("br"));
    wrap.appendChild(hint);

    const toggle = document.createElement("button");
    toggle.className = "st-toggle";
    toggle.type = "button";
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", "false");
    toggle.setAttribute("aria-label", t("dg.toggleLabel"));
    toggle.dataset.sxLabel = "dg.toggleLabel";
    row.appendChild(wrap);
    row.appendChild(toggle);
    field.appendChild(row);

    const sp = document.getElementById("sx-sp-field");
    body.insertBefore(field, sp ? (sp.nextSibling || null) : (actions || null));

    let on = false;
    fetch(BASE + "/danger", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : { on: false }))
      .then((d) => { on = d.on === true; toggle.setAttribute("aria-checked", on ? "true" : "false"); })
      .catch(() => {});

    toggle.addEventListener("click", async () => {
      const next = !on;
      try {
        const r = await fetch(BASE + "/danger", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ on: next }),
        });
        const d = r.ok ? await r.json() : {};
        on = d.on === true;
      } catch (e) { /* 写不进去就维持原状 */ }
      toggle.setAttribute("aria-checked", on ? "true" : "false");
    });
  }

  // ---------- 插件开关（挂进页面的设置抽屉） ----------
  // 清单由转发层按配置现读：配置里新挂一个插件，它自己就出现在这里，这一页不用改。
  function pluginLabel(p, lang) {
    const en = lang === "en";
    return { name: (en ? (p.name_en || p.name) : p.name) || p.id,
             desc: (en ? (p.desc_en || p.desc) : p.desc) || "" };
  }

  function repaintPluginNames() {
    if (plugCache && plugHost && document.body.contains(plugHost)) renderPluginRows(plugCache, plugHost);
  }

  function renderPluginRows(data, host) {
    const lang = curLang();
    const list = Array.isArray(data) ? data : ((data && data.plugins) || []);
    const allOff = !!(data && data.all_off === true);
    plugCache = { plugins: list, all_off: allOff };
    plugHost = host;
    host.innerHTML = "";
    if (list.length) {
      const row = document.createElement("div");
      row.className = "toggle-row";
      row.id = "sx-pl-alloff-row";
      const wrap = document.createElement("span");
      const ttl = document.createElement("span");
      ttl.textContent = t("pl.allOff");
      wrap.appendChild(ttl);
      const toggle = document.createElement("button");
      toggle.className = "st-toggle";
      toggle.type = "button";
      toggle.id = "sx-pl-alloff";
      toggle.setAttribute("role", "switch");
      toggle.setAttribute("aria-checked", allOff ? "true" : "false");
      toggle.setAttribute("aria-label", t("pl.allOffLabel"));
      toggle.addEventListener("click", async () => {
        const was = toggle.getAttribute("aria-checked") === "true";
        const next = !was;
        toggle.setAttribute("aria-checked", next ? "true" : "false");
        try {
          const r = await fetch(BASE + "/plugins", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ all_off: next }),
          });
          const d = r.ok ? await r.json() : {};
          if (!Array.isArray(d.plugins)) throw new Error("bad reply");
          renderPluginRows({ plugins: d.plugins, all_off: d.all_off === true }, host);
        } catch (e) {
          toggle.setAttribute("aria-checked", was ? "true" : "false");
        }
      });
      row.appendChild(wrap);
      row.appendChild(toggle);
      host.appendChild(row);
    }
    list.forEach((p) => {
      const row = document.createElement("div");
      row.className = "toggle-row";
      const wrap = document.createElement("span");
      const ttl = document.createElement("span");
      const label = pluginLabel(p, lang);
      ttl.textContent = label.name;
      wrap.appendChild(ttl);
      if (label.desc) {
        wrap.appendChild(document.createElement("br"));
        const hint = document.createElement("span");
        hint.className = "muted small";
        hint.textContent = label.desc;
        wrap.appendChild(hint);
      }
      const toggle = document.createElement("button");
      toggle.className = "st-toggle";
      toggle.type = "button";
      toggle.setAttribute("role", "switch");
      toggle.setAttribute("aria-checked", (!allOff && p.on) ? "true" : "false");
      toggle.setAttribute("aria-label", ttl.textContent);
      toggle.disabled = allOff;
      if (allOff) {
        row.style.opacity = "0.45";
        toggle.style.cursor = "not-allowed";
      }
      toggle.addEventListener("click", async () => {
        const was = toggle.getAttribute("aria-checked") === "true";
        const next = !was;
        toggle.setAttribute("aria-checked", next ? "true" : "false");   // 先动，没写成再翻回去
        try {
          const r = await fetch(BASE + "/plugins", {
            method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ id: p.id, on: next }),
          });
          const d = r.ok ? await r.json() : {};
          if (!Array.isArray(d.plugins)) throw new Error("bad reply");
          renderPluginRows({ plugins: d.plugins, all_off: d.all_off === true }, host);
        } catch (e) {
          toggle.setAttribute("aria-checked", was ? "true" : "false");
        }
      });
      row.appendChild(wrap);
      row.appendChild(toggle);
      host.appendChild(row);
    });
  }

  function mountPluginField() {
    if (document.getElementById("sx-pl-field")) return;   // 挂上过就不再动它
    const drawer = document.getElementById("drawer");
    const body = drawer && drawer.querySelector(".st-drawer__body");
    if (!body) return;
    const actions = body.querySelector(".drawer-actions");

    const field = document.createElement("div");
    field.className = "st-field";
    field.id = "sx-pl-field";

    const label = document.createElement("div");
    label.className = "st-label";
    mark(label, "pl.title");
    const scope = document.createElement("span");
    scope.className = "muted small";
    scope.textContent = " ";
    mark(scope, "pl.scope");
    label.appendChild(scope);
    field.appendChild(label);

    const host = document.createElement("div");
    host.id = "sx-pl-list";
    host.style.marginTop = "6px";
    field.appendChild(host);

    // 危险模式那块后面；没有就退到外观后面，再没有就排在操作栏之前
    const dg = document.getElementById("sx-dg-field");
    const ap = document.getElementById("sx-ap-field");
    const after = dg || ap;
    body.insertBefore(field, after ? (after.nextSibling || null) : (actions || null));

    fetch(BASE + "/plugins", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : {}))
      .then((d) => {
        if (Array.isArray(d.plugins) && d.plugins.length) renderPluginRows({ plugins: d.plugins, all_off: d.all_off === true }, host);
        else field.style.display = "none";
      })
      .catch(() => { field.title = t("pl.unreadable"); });
  }

  function mountPromptField() {
    if (document.getElementById("sx-sp-field")) return;   // 挂上过就不再动它
    const drawer = document.getElementById("drawer");
    const body = drawer && drawer.querySelector(".st-drawer__body");
    if (!body) return;
    const actions = body.querySelector(".drawer-actions");

    const field = document.createElement("div");
    field.className = "st-field";
    field.id = "sx-sp-field";

    const label = document.createElement("label");
    label.className = "st-label";
    mark(label, "sp.title");
    const scope = document.createElement("span");
    scope.className = "muted small";
    scope.textContent = " ";
    mark(scope, "sp.scope");
    label.appendChild(scope);
    field.appendChild(label);

    const toggleRow = document.createElement("div");
    toggleRow.className = "toggle-row";
    const textWrap = document.createElement("span");
    const title = document.createElement("span");
    mark(title, "sp.toggle");
    textWrap.appendChild(title);
    const toggle = document.createElement("button");
    toggle.className = "st-toggle";
    toggle.type = "button";
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", "false");
    toggle.setAttribute("aria-label", t("sp.toggleLabel"));
    toggle.dataset.sxLabel = "sp.toggleLabel";
    toggleRow.appendChild(textWrap);
    toggleRow.appendChild(toggle);
    field.appendChild(toggleRow);

    const sel = document.createElement("select");
    sel.className = "st-input";
    sel.id = "sx-sp-preset";
    sel.style.marginTop = "8px";
    field.appendChild(sel);

    const area = document.createElement("textarea");
    area.className = "st-input";
    area.rows = 6;
    area.style.marginTop = "8px";
    area.placeholder = t("sp.placeholder"); area.dataset.sxPh = "sp.placeholder";
    field.appendChild(area);

    const note = document.createElement("span");
    note.className = "muted small";
    field.appendChild(note);

    const save = document.createElement("button");
    save.className = "st-btn st-btn--secondary";
    save.type = "button";
    mark(save, "sp.save");
    save.style.marginTop = "8px";
    field.appendChild(save);

    // 外观那一段要在前面：它已经挂上就排在它后面，否则排在操作栏之前
    const apField = document.getElementById("sx-ap-field");
    body.insertBefore(field, apField ? (apField.nextSibling || null) : (actions || null));
    spMounted = true;

    let enabled = false;
    toggle.addEventListener("click", () => {
      enabled = !enabled;
      toggle.setAttribute("aria-checked", enabled ? "true" : "false");
    });

    async function loadPreset(id) {
      area.readOnly = false;
      if (id === "none") { area.value = ""; return; }
      try {
        const r = await fetch(BASE + "/preset?id=" + encodeURIComponent(id), { cache: "no-store" });
        area.value = r.ok ? await r.text() : "";
      } catch (e) { area.value = ""; }
    }
    sel.addEventListener("change", () => loadPreset(sel.value));

    save.addEventListener("click", async () => {
      const body2 = { enabled: enabled, preset: sel.value, text: area.value };
      try {
        const r = await fetch(BASE + "/sysprompt", { method: "POST",
          headers: { "Content-Type": "application/json" }, body: JSON.stringify(body2) });
        const j = await r.json();
        if (!j.ok) throw new Error("save failed");
        markText(note, enabled ? "sp.saved" : "sp.savedOff");
      } catch (e) { markText(note, "sp.failed"); }
    });

    fetch(BASE + "/sysprompt", { cache: "no-store" }).then((r) => r.json()).then((cfg) => {
      spState = cfg || spState;
      enabled = cfg.enabled === true;
      toggle.setAttribute("aria-checked", enabled ? "true" : "false");
      sel.innerHTML = "";
      (cfg.presets || []).forEach((p) => {
        const o = document.createElement("option");
        o.value = p.id;
        o.dataset.title = p.title;
        o.textContent = presetTitle(p.id, p.title);
        if (p.id === cfg.preset) o.selected = true;
        sel.appendChild(o);
      });
      area.readOnly = false;
      area.value = cfg.text || "";
      markText(note, "sp.note");
      if (cfg.preset && cfg.preset !== "none" && !cfg.text) loadPreset(cfg.preset);
    }).catch(() => { markText(note, "sp.unreadable"); });
  }

  // ---------- 回复里的 emoji ----------
  // 只动助手气泡里的正文：用户消息、代码块、链接、公式、工具卡一律不碰；中文标点与数学符号也不在匹配范围里。
  // 一条序列正则搞定：变体选择符、肤色修饰符、ZWJ 家族、裁剪旗帜、键帽都算一整段，删的时候不会留下半个字符。
  const EMOJI_KEY = "sx.emoji";            // on / off，没存过算开
  const EM_SEQ = /\p{Extended_Pictographic}(?:\uFE0E|\uFE0F)?(?:\p{Emoji_Modifier})?(?:\u200D\p{Extended_Pictographic}(?:\uFE0E|\uFE0F)?(?:\p{Emoji_Modifier})?)*[\u{E0020}-\u{E007F}]*|[\u{1F1E6}-\u{1F1FF}]{2}|[0-9#*]\uFE0F?\u20E3/gu;
  const EM_MAYBE = /\p{Extended_Pictographic}|[\u{1F1E6}-\u{1F1FF}]|\u20E3/u;
  // © ® ™ ‼ ⁉ ↔ ↕ ✔ ✗ ✘ 这些平时当排版符号用，裸写时留着；后面跟了变体选择符或成了序列才当 emoji 删
  const EM_KEEP = new Set([..."©®™‼⁉↔↕✔✗✘"]);
  // 这些子树整块不看：代码、行内代码、链接地址、公式、工具卡、还有页面自己折起来的那段泄漏说明
  const EM_SKIP = "pre, code, kbd, samp, a, [contenteditable], .katex, mjx-container, .tool-call, .sx-leak";

  let emojiOn = readPref(EMOJI_KEY) !== "off";
  let emWatching = false;
  let emBusy = false;                      // 我正在写，这一批记录不看
  let emPending = new Set();               // 一批要看的节点，同一个节点只算一次
  let emTouched = [];                      // 改过的文本节点，关掉开关时按原样还回去
  let emOrig = new WeakMap();              // 节点 -> 没过滤前的原文
  let emWrote = new WeakMap();             // 节点 -> 我上次写进去的值，自己写的那一下不再走一遍

  function emStrip(s) {
    return s.replace(EM_SEQ, (m) => (m.length === 1 && EM_KEEP.has(m) ? m : ""));
  }

  function emFilterText(node) {
    if (!emojiOn || !node || node.nodeType !== 3) return false;
    const cur = node.data;
    if (!cur || cur === emWrote.get(node) || !EM_MAYBE.test(cur)) return false;
    const out = emStrip(cur);
    if (out === cur) return false;
    if (!emOrig.has(node)) emOrig.set(node, cur);
    if (emTouched.length > 4000) emTouched = emTouched.filter((n) => n.isConnected);
    emTouched.push(node);
    emWrote.set(node, out);
    node.data = out;                       // 只改这一个文本节点，不换节点，光标与滚动就不会动
    return true;
  }

  function emWalk(root) {
    if (!emojiOn || !root) return;
    if (root.nodeType === 3) { emFilterText(root); return; }
    if (root.nodeType !== 1) return;
    // 只处理助手气泡里的正文；用户消息、代码、链接、公式在过滤谓词里就挡掉了
    if (!root.closest(".st-bubble") && !root.querySelector(".st-bubble")) return;
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode(n) {
        const p = n.parentElement;
        if (!p || !n.data || !EM_MAYBE.test(n.data)) return NodeFilter.FILTER_REJECT;
        if (!p.closest(".st-bubble") || p.closest(".st-msg--user")) return NodeFilter.FILTER_REJECT;
        return p.closest(EM_SKIP) ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
      },
    });
    const hits = [];
    while (walk.nextNode()) hits.push(walk.currentNode);
    for (const n of hits) emFilterText(n);
  }

  function emScanAll() {
    if (!emojiOn) return;
    for (const b of document.querySelectorAll("#chat .st-msg--assistant .st-bubble")) emWalk(b);
  }

  // 开关关掉：把改过的节点还回原文（页面重画过的节点已经不在文档里，跳过）
  function emRestore() {
    for (const n of emTouched) {
      const o = emOrig.get(n);
      if (!n.isConnected || o == null || n.data === o) continue;
      emWrote.delete(n);
      n.data = o;
    }
    emTouched = [];
  }

  // 页面流式时每帧把整个气泡的 innerHTML 重写一遍，变更记录已经按帧成批送到这里，同一节点只算一次。
  // 在观察者回调里同步处理：回调是微任务，跑在浏览器绘制之前，所以 emoji 一帧都不会被画出来；
  // 放进 requestAnimationFrame 反而晚一帧，严格控制下能看见一闪。
  function emFlow(nodes) {
    if (!emojiOn) return;
    for (const n of nodes) emPending.add(n);
    if (emBusy) return;                    // 我自己写出来的记录不跟自己转圈
    emBusy = true;
    try {
      const batch = [...emPending];
      emPending.clear();
      if (!document.hidden) for (const n of batch) emWalk(n);   // 后台不干活，回到前台补一次全量
    } finally { emBusy = false; }
  }

  function setEmojiOn(on) {
    emojiOn = !!on;
    writePref(EMOJI_KEY, emojiOn ? "on" : "off");
    const sw = document.getElementById("sx-emoji-toggle");
    if (sw) setAttr(sw, "aria-checked", emojiOn ? "true" : "false");
    if (!emojiOn) { emPending.clear(); emRestore(); return; }   // 关：把已经改过的回复还回去
    emScanAll();
  }

  function startEmoji() {
    const host = document.getElementById("chat");
    if (!host) return;
    if (emWatching) return;
    emWatching = true;
    new MutationObserver((recs) => {
      if (!emojiOn) return;
      const batch = [];
      for (const r of recs) {
        if (r.type === "characterData") { batch.push(r.target); continue; }
        for (const n of r.addedNodes) if (n.nodeType === 1 || n.nodeType === 3) batch.push(n);
      }
      emFlow(batch);
    }).observe(host, { childList: true, subtree: true, characterData: true });
    document.addEventListener("visibilitychange", () => { if (!document.hidden && emojiOn) emScanAll(); });
    emScanAll();                                  // 从盘上回填的会话、刷新后已经画出来的回复
  }

  // ---------- 翻译与语言清理 ----------
  // 思考翻译照 DSH 官方 cot-translation 的做法：展开思考时自动翻译，整段完成后换成译文，流式里没写完的尾巴保留原文；
  // 片段按原文缓存，折叠/重开/刷新后直接复用；失败保留原文并可重试；「查看原文 / 查看译文」随时切。
  // 片段切分与顺序请求照 packages/experimental/client-ui-cot-translation/src/client/translation.ts，
  // 翻译走免登录的 Bing（Edge）或 Google 端点，只在浏览器里发请求，不碰页面原有代码。
  // 正文混合语言清理：按整条回复判断中/日/英/韩哪种占主体，段落里混入别的语言文字就整段改写，
  // 只替换页面显示，原文与存档不动；链接、代码、公式等非纯文字段落跳过。
  const COT_KEY = "sx.cot";               // JSON: {on, provider, target, mix}
  const COT_CACHE_KEY = "sx.cotcache";     // provider|target|hash|len -> 译文，最多留 COT_CACHE_MAX 条
  const COT_MAX_CHARS = 4000;             // 官方 translator 的 maxTextChars 默认值（UTF-16 码元）
  const COT_CACHE_MAX = 300;
  const COT_TIMEOUT_MS = 10000;
  let cotOn = false, cotProvider = "bing", cotTarget = "auto", mixOn = false;
  let cotCacheMap = null, cotCacheTimer = null;
  let cotEpoch = 0;                       // 设置/语言一变就加一，旧请求的结果不再采纳
  let cotWatching = false, cotReconciling = false, cotAgain = false;
  const cotStates = new WeakMap();        // 消息对象 -> 翻译状态（收起再展开、流式重画都还在）

  // 正文混合语言清理的状态
  const MIX_BLOCK_SEL = "p, h1, h2, h3, h4, h5, h6, li, blockquote";
  const MIX_ALLOWED_INLINE = new Set(["STRONG", "EM", "B", "I", "U", "S", "DEL", "MARK", "BR", "SUP", "SUB"]);
  const MIX_SKIP_ANY = "a, code, pre, kbd, samp, img, svg, picture, video, audio, canvas, iframe, button, input, select, textarea, .chat-math, .katex, mjx-container, .tool-call, .sx-leak, .st-code, figure, table, ul, ol";
  const mixBlockState = new WeakMap();    // 块元素 -> {origText, origHTML, applied}
  const mixPending = new Map();           // cotCacheKey -> token
  const mixFailed = new Set();            // 翻译失败的 key，本轮不再重试
  const mixQueue = [];
  let mixTouched = [];
  let mixTouchedSet = new WeakSet();
  let mixRunning = false, mixEpoch = 0;
  let mixReconciling = false, mixAgain = false;
  let mixAbort = null;

  function cotLoad() {
    try {
      const v = JSON.parse(readPref(COT_KEY) || "{}") || {};
      cotOn = v.on === true;
      cotProvider = v.provider === "google" ? "google" : "bing";
      cotTarget = typeof v.target === "string" && v.target ? v.target : "auto";
      mixOn = v.mix === true;
    } catch (e) { cotOn = false; cotProvider = "bing"; cotTarget = "auto"; mixOn = false; }
  }

  function writeCotPref() {
    writePref(COT_KEY, JSON.stringify({ on: cotOn, provider: cotProvider, target: cotTarget, mix: mixOn }));
  }

  function cotSave() {
    writeCotPref();
    cotEpoch++;
    cotReconcile();
  }

  function cotCacheLoad() {
    if (cotCacheMap) return cotCacheMap;
    cotCacheMap = new Map();
    try {
      const raw = JSON.parse(readPref(COT_CACHE_KEY) || "[]");
      if (Array.isArray(raw)) raw.forEach((e) => {
        if (Array.isArray(e) && typeof e[0] === "string" && typeof e[1] === "string") cotCacheMap.set(e[0], e[1]);
      });
    } catch (e) { cotCacheMap = new Map(); }
    return cotCacheMap;
  }

  function cotCacheKey(provider, target, text) {
    return provider + "|" + target + "|" + shortHash(text) + "|" + text.length;
  }

  function cotCacheGet(provider, target, text) {
    const c = cotCacheLoad();
    const k = cotCacheKey(provider, target, text);
    const v = c.get(k);
    if (v != null) { c.delete(k); c.set(k, v); }       // 用过的排到末尾，淘汰时先扔最旧的
    return v;
  }

  function cotCacheFlush() {
    if (cotCacheTimer) { clearTimeout(cotCacheTimer); cotCacheTimer = null; }
    if (!cotCacheMap) return;
    try { writePref(COT_CACHE_KEY, JSON.stringify([...cotCacheMap])); } catch (e) { /* 存不住就只在这次页面里用 */ }
  }

  function cotCacheSet(provider, target, text, translated) {
    const c = cotCacheLoad();
    const k = cotCacheKey(provider, target, text);
    c.delete(k);
    c.set(k, translated);
    while (c.size > COT_CACHE_MAX) c.delete(c.keys().next().value);
    if (cotCacheTimer) return;
    cotCacheTimer = setTimeout(cotCacheFlush, 500);
  }

  function cotResolvedTarget() {
    const raw = cotTarget === "auto" ? curLang() : cotTarget;
    return String(raw || "en").toLowerCase();
  }

  // 语言标签归一（照官方 provider.ts）：中文区分简繁，其他原样传
  function cotProviderLang(tag, provider) {
    const l = String(tag || "").toLowerCase();
    if (["zh", "zh-cn", "zh-sg", "zh-hans"].includes(l)) return provider === "google" ? "zh-CN" : "zh-Hans";
    if (["zh-tw", "zh-hk", "zh-mo", "zh-hant"].includes(l)) return provider === "google" ? "zh-TW" : "zh-Hant";
    return tag;
  }

  // 原文已经是目标语言的主体文字（比如中文界面下思考本来就是中文）就不必翻译，也不显示工具条
  function cotNeedsTranslation(text, target) {
    const s = String(text || "").trim();
    if (!s) return false;
    const sample = s.slice(0, 4000);
    let cjk = 0, kana = 0, hangul = 0, latin = 0;
    for (const ch of sample) {
      const c = ch.codePointAt(0);
      if ((c >= 0x4e00 && c <= 0x9fff) || (c >= 0x3400 && c <= 0x4dbf)) cjk++;
      else if (c >= 0x3040 && c <= 0x30ff) kana++;
      else if (c >= 0xac00 && c <= 0xd7af) hangul++;
      else if ((c >= 0x41 && c <= 0x5a) || (c >= 0x61 && c <= 0x7a) || (c >= 0xc0 && c <= 0x24f)) latin++;
    }
    const t = target.toLowerCase();
    if (t.startsWith("zh")) return (cjk + kana) / Math.max(1, cjk + kana + latin + hangul) < 0.5;
    if (t.startsWith("ja")) return kana / Math.max(1, cjk + kana + latin) < 0.1;
    if (t.startsWith("ko")) return hangul / Math.max(1, cjk + kana + hangul + latin) < 0.5;
    return (cjk + kana + hangul) / Math.max(1, cjk + kana + hangul + latin) > 0.2;
  }

  // 按空行分完整段落，超过 maxChars 的长段再按空白切开；保留原样的空白与 Unicode 代理对
  function cotFragments(text, running, maxChars) {
    const result = [];
    const separator = /\r?\n(?:[\t ]*\r?\n)+/g;
    let start = 0;
    while (true) {
      const match = separator.exec(text);
      let remaining = text.slice(start, match ? match.index : text.length);
      while (remaining.length > maxChars) {
        let cut = maxChars;
        const code = remaining.charCodeAt(cut - 1);
        if (code >= 0xd800 && code <= 0xdbff) cut -= 1;
        const whitespace = remaining.slice(0, cut).search(/\s+\S*$/);
        if (whitespace > 0) cut = whitespace;
        const source = remaining.slice(0, cut);
        remaining = remaining.slice(cut);
        const suffixMatch = remaining.match(/^\s+/);
        const suffix = suffixMatch ? suffixMatch[0] : "";
        remaining = remaining.slice(suffix.length);
        result.push({ text: source, suffix: suffix, complete: true });
      }
      result.push({ text: remaining, suffix: match ? match[0] : "", complete: match !== null || !running });
      if (match === null) return result;
      start = match.index + match[0].length;
    }
  }

  function cotRequest(text, provider, target) {
    if (!text) return Promise.resolve("");
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), COT_TIMEOUT_MS) : null;
    let url, init;
    if (provider === "google") {
      const form = new URLSearchParams({ client: "gtx", sl: "auto", tl: cotProviderLang(target, "google"), dt: "t", q: text });
      url = "https://translate.googleapis.com/translate_a/single";
      init = { method: "POST", body: form.toString(), headers: { "content-type": "application/x-www-form-urlencoded" } };
    } else {
      url = "https://edge.microsoft.com/translate/translatetext?to=" +
        encodeURIComponent(cotProviderLang(target, "bing")) + "&isEnterpriseClient=false";
      init = { method: "POST", body: JSON.stringify([text]), headers: { "content-type": "application/json" } };
    }
    if (ctrl) init.signal = ctrl.signal;
    return fetch(url, init).then((r) => {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }).then((payload) => {
      let out = null;
      if (provider === "google") {
        if (!Array.isArray(payload) || !Array.isArray(payload[0])) throw new Error("bad response");
        out = payload[0].map((seg) => (Array.isArray(seg) && typeof seg[0] === "string" ? seg[0] : "")).join("");
      } else {
        const first = Array.isArray(payload) ? payload[0] : null;
        out = first && first.translations && first.translations[0] && typeof first.translations[0].text === "string"
          ? first.translations[0].text : null;
        if (out == null) throw new Error("bad response");
      }
      return out;
    }).finally(() => { if (timer) clearTimeout(timer); });
  }

  function cotDisplayText(state, fragments) {
    return fragments.map((f) => {
      const cached = f.complete && f.text.trim() !== "" ? state.cache.get(f.text) : undefined;
      return (cached != null ? cached : f.text) + f.suffix;
    }).join("");
  }

  function cotBuildBar(bar) {
    const chip = document.createElement("button");
    chip.type = "button"; chip.className = "sx-tr-chip"; chip.dataset.sxTr = "toggle";
    const spin = document.createElement("span");
    spin.className = "sx-tr-spin"; spin.hidden = true; spin.setAttribute("aria-hidden", "true");
    const fail = document.createElement("span");
    fail.className = "sx-tr-fail";
    const retry = document.createElement("button");
    retry.type = "button"; retry.className = "sx-tr-chip"; retry.dataset.sxTr = "retry";
    bar.append(chip, spin, fail, retry);
    bar._sx = { chip: chip, spin: spin, fail: fail, retry: retry };
  }

  function cotEnsureBar(det, body, offered) {
    let bar = det.querySelector(":scope > .sx-tr-bar");
    if (!offered) { if (bar) bar.remove(); return null; }
    if (!bar) {
      bar = document.createElement("div");
      bar.className = "sx-tr-bar";
      det.insertBefore(bar, body);
    }
    return bar;
  }

  function cotPaintBar(bar, state) {
    if (!bar) return;
    if (!bar._sx) cotBuildBar(bar);
    const parts = bar._sx;
    const toggleLabel = state.showOriginal ? t("tr.viewTranslation") : t("tr.viewOriginal");
    setText(parts.chip, toggleLabel);
    setAttr(parts.chip, "aria-label", toggleLabel);
    setProp(parts.chip, "hidden", state.failed);
    setProp(parts.spin, "hidden", !(state.pending && !state.failed));
    setProp(parts.fail, "hidden", !state.failed);
    setProp(parts.retry, "hidden", !state.failed);
    if (state.failed) { setText(parts.fail, t("tr.failed")); setText(parts.retry, t("tr.retry")); }
  }

  function cotStartTranslate(m, state, text) {
    state.pending = true;
    const gen = state.gen, key = state.key, provider = state.provider, target = state.target;
    cotRequest(text, provider, target).then((translated) => {
      if (state.gen !== gen || state.key !== key || cotStates.get(m) !== state) return;
      state.pending = false;
      state.cache.set(text, translated);
      cotCacheSet(provider, target, text, translated);
      cotReconcile();
    }, () => {
      if (state.gen !== gen || state.key !== key || cotStates.get(m) !== state) return;
      state.pending = false;
      state.failed = true;
      cotReconcile();
    });
  }

  function cotReconcile() {
    if (cotReconciling) { cotAgain = true; return; }
    cotReconciling = true;
    try {
      const msgs = pageVar("messages") || [];
      const busy = pageVar("busy");
      const target = cotResolvedTarget();
      for (const el of document.querySelectorAll("#chat .st-msg--assistant")) {
        const m = msgs[Number(el.dataset.i)];
        const det = el.querySelector("details.think");
        const body = el.querySelector(".thinking");
        if (!m || !m.reasoning || !det || !body || det.hidden) continue;
        const wantKey = cotOn ? cotProvider + "|" + target : "off";
        let state = cotStates.get(m);
        if (!state || state.epoch !== cotEpoch || state.key !== wantKey) {
          if (state) state.gen++;
          state = { gen: state ? state.gen + 1 : 1, epoch: cotEpoch, key: wantKey,
            provider: cotProvider, target: target, showOriginal: false, failed: false, pending: false, cache: new Map() };
          cotStates.set(m, state);
        }
        const offered = cotOn && cotNeedsTranslation(m.reasoning, target);
        const bar = cotEnsureBar(det, body, offered);
        if (!det.open) continue;                        // 折叠着不动正文，预览保持原文
        if (!offered) {
          if (body.textContent !== m.reasoning) body.textContent = m.reasoning;
          continue;
        }
        const running = !!(busy && busy.msg === m);
        const fragments = cotFragments(m.reasoning, running, COT_MAX_CHARS);
        for (const f of fragments) {
          if (!f.complete || f.text.trim() === "" || state.cache.has(f.text)) continue;
          const hit = cotCacheGet(state.provider, target, f.text);
          if (hit != null) state.cache.set(f.text, hit);
        }
        let next = null;
        if (!state.failed && !state.pending) {
          next = fragments.find((f) => f.complete && f.text.trim() !== "" && !state.cache.has(f.text));
        }
        const text = state.showOriginal || state.failed ? m.reasoning : cotDisplayText(state, fragments);
        if (body.textContent !== text) body.textContent = text;
        if (next) cotStartTranslate(m, state, next.text);
        cotPaintBar(bar, state);
      }
    } finally {
      cotReconciling = false;
      if (cotAgain) { cotAgain = false; Promise.resolve().then(cotReconcile); }
    }
  }

  // ---------- 正文混合语言清理 ----------
  // 整条回复统一判断中/日/英/韩哪种占主体；哪段混进了别的文字，就把那段改写成主体语言后只改显示。
  function mixCount(text) {
    let han = 0, kana = 0, hangul = 0, latin = 0;
    for (const ch of text) {
      const c = ch.codePointAt(0);
      if ((c >= 0x4e00 && c <= 0x9fff) || (c >= 0x3400 && c <= 0x4dbf)) han++;
      else if ((c >= 0x3040 && c <= 0x30ff) || (c >= 0x31f0 && c <= 0x31ff) || (c >= 0xff66 && c <= 0xff9d)) kana++;
      else if ((c >= 0xac00 && c <= 0xd7af) || (c >= 0x1100 && c <= 0x11ff) || (c >= 0x3130 && c <= 0x318f)) hangul++;
      else if ((c >= 0x41 && c <= 0x5a) || (c >= 0x61 && c <= 0x7a) || (c >= 0xc0 && c <= 0x24f)) latin++;
    }
    return { han: han, kana: kana, hangul: hangul, latin: latin };
  }

  function mixLangFromCounts(c) {
    if (c.han + c.kana + c.hangul + c.latin === 0) return "";
    const jaPresent = c.kana > 0 && c.kana / (c.han + c.kana) >= 0.25;
    const score = {
      zh: jaPresent ? 0 : c.han,
      ja: jaPresent ? c.han + c.kana : c.kana,
      ko: c.hangul,
      en: c.latin * 0.25,
    };
    let lang = "zh", best = -1;
    for (const k of ["zh", "ja", "ko", "en"]) {
      if (score[k] > best) { best = score[k]; lang = k; }
    }
    return best > 0 ? lang : "";
  }

  function mixNeedsTarget(text, target) {
    const c = mixCount(text);
    if (c.han + c.kana + c.hangul + c.latin === 0) return false;
    if (target === "zh") return c.kana > 0 || c.hangul > 0 || c.latin >= 2;
    if (target === "ja") return c.hangul > 0 || c.latin >= 2;
    if (target === "ko") return c.han > 0 || c.kana > 0 || c.latin >= 2;
    return c.han > 0 || c.kana > 0 || c.hangul > 0;
  }

  function mixBlockText(block) {
    let out = "";
    const visit = (n) => {
      if (n.nodeType === 3) { out += n.data; return; }
      if (n.nodeType !== 1) return;
      if (n.tagName === "BR") { out += "\n"; return; }
      for (const c of n.childNodes) visit(c);
    };
    for (const c of block.childNodes) visit(c);
    return out;
  }

  function mixBlockEligible(block) {
    if (!block) return false;
    if (block.closest(".st-msg--user, .tool-call, .st-code, .sx-leak, .msg-error, figure, table")) return false;
    if (block.querySelector(MIX_SKIP_ANY)) return false;
    for (const el of block.querySelectorAll("*")) {
      if (!MIX_ALLOWED_INLINE.has(el.tagName)) return false;
    }
    const text = mixBlockText(block);
    if (!text.trim() || text.length > COT_MAX_CHARS) return false;
    if (/https?:\/\/|www\./i.test(text)) return false;
    return true;
  }

  function mixSetBlock(block, bs, translated) {
    const out = String(translated || "").trim();
    if (!out || bs.applied === out) return;
    bs.applied = out;
    if (!mixTouchedSet.has(block)) {
      mixTouchedSet.add(block);
      mixTouched.push(block);
    }
    const frag = document.createDocumentFragment();
    out.split("\n").forEach((line, i) => {
      if (i) frag.appendChild(document.createElement("br"));
      frag.appendChild(document.createTextNode(line));
    });
    block.replaceChildren(frag);
  }

  function mixRestoreBlock(block) {
    const bs = mixBlockState.get(block);
    if (bs && bs.applied != null && block.isConnected) {
      block.innerHTML = bs.origHTML;
      bs.applied = null;
    }
  }

  function mixReset() {
    mixEpoch++;
    if (mixAbort) { try { mixAbort.abort(); } catch (e) { /* 已经结束 */ } mixAbort = null; }
    mixQueue.length = 0;
    mixPending.clear();
    mixFailed.clear();
    for (const b of mixTouched) mixRestoreBlock(b);
    mixTouched = [];
    mixTouchedSet = new WeakSet();
  }

  function mixLocalPrompt(text, lang) {
    if (lang === "zh") return "下面是一段中文正文，里面夹杂了其他语言的词句。请把整段改写为自然的中文，只把外语词句改成中文，尽量保留原意和原有措辞，不要解释，不要加引号，只输出改写后的整段正文：\n\n" + text;
    if (lang === "ja") return "以下は日本語の本文で、他の言語の語句が混ざっています。全体を自然な日本語に書き直し、外国語の部分だけを日本語に直してください。意味と元の言い回しをできるだけ保ち、説明や引用符は付けず、書き直した本文だけを出力してください：\n\n" + text;
    if (lang === "ko") return "아래는 다른 언어의 표현이 섞인 한국어 본문입니다. 전체를 자연스러운 한국어로 다시 쓰고, 외국어 부분만 한국어로 고쳐 주세요. 뜻과 원래 표현을 최대한 유지하고, 설명이나 따옴표 없이 다시 쓴 본문만 출력하세요:\n\n" + text;
    return "Below is an English paragraph with some words or phrases in other languages. Rewrite the whole paragraph in natural English, replacing only the foreign-language parts, keeping the meaning and original wording as much as possible. Output only the rewritten paragraph, with no explanation or quotes:\n\n" + text;
  }

  const MIX_META_RE = /(?:无需|无须|不需要|不必)(?:改写|修改)|(?:未|没有|并未|不)夹杂|整段已(?:经)?是|(?:原文|改写|翻译|处理|修改)如下|如果将.{0,40}(?:改|翻)|改为(?:中文|英文|日文|韩文)|^(?:以下|下面)(?:是|为).{0,12}(?:改写|翻译|正文|原文)/;

  function mixValidRewrite(orig, out, target) {
    const a = String(orig || "").trim();
    const b = String(out || "").trim();
    if (!a || !b) return false;
    if (MIX_META_RE.test(b)) return false;
    const before = mixCount(a), after = mixCount(b);
    const dominant = mixLangFromCounts(before);
    const limit = dominant && dominant !== target ? 4 : 1.6;
    if (b.length > a.length * limit + 60) return false;
    if (dominant === target && a.indexOf("\n") < 0 && /\n\s*\n/.test(b)) return false;
    if (target === "zh") {
      if (before.latin >= 2 && after.latin >= before.latin) return false;
      if (before.kana > 0 && after.kana >= before.kana) return false;
      if (before.hangul > 0 && after.hangul >= before.hangul) return false;
    } else if (target === "ja") {
      if (before.latin >= 2 && after.latin >= before.latin) return false;
      if (before.hangul > 0 && after.hangul >= before.hangul) return false;
    } else if (target === "ko") {
      if (before.latin >= 2 && after.latin >= before.latin) return false;
      if (before.han > 0 && after.han >= before.han) return false;
      if (before.kana > 0 && after.kana >= before.kana) return false;
    } else if (target === "en") {
      if (before.han > 0 && after.han >= before.han) return false;
      if (before.kana > 0 && after.kana >= before.kana) return false;
      if (before.hangul > 0 && after.hangul >= before.hangul) return false;
    }
    return true;
  }

  function mixLocalTranslate(text, lang, signal) {
    const maxTokens = Math.max(256, Math.min(4096, Math.ceil(text.length * 2) + 128));
    const body = {
      model: "strata",
      messages: [{ role: "user", content: mixLocalPrompt(text, lang) }],
      max_tokens: maxTokens,
      temperature: 0,
      enable_thinking: false,
      chat_template_kwargs: { enable_thinking: false },
      stream: false,
    };
    return fetch("/v1/chat/completions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: signal,
    }).then((r) => {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }).then((d) => {
      const msg = d && d.choices && d.choices[0] && d.choices[0].message;
      let out = String((msg && (msg.content || msg.reasoning_content || "")) || "").trim();
      out = out.replace(/^```[^\n]*\n?/, "").replace(/\n?```$/, "").trim();
      const quoted = out.match(/^["“「]([\s\S]*?)["”」]$/);
      if (quoted) out = quoted[1].trim();
      return mixValidRewrite(text, out, lang) ? out : "";
    });
  }

  function mixPause() {
    if (mixAbort) { try { mixAbort.abort(); } catch (e) { /* 已经结束 */ } }
  }

  function mixRun() {
    if (!mixOn || mixRunning || !mixQueue.length) return;
    const busy = pageVar("busy");
    if (busy && busy.msg) { mixPause(); return; }
    const item = mixQueue.shift();
    mixRunning = true;
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    mixAbort = ctrl;
    mixLocalTranslate(item.text, item.target, ctrl ? ctrl.signal : undefined).then((tr) => {
      const out = String(tr || "").trim();
      if (mixPending.get(item.key) === item.token) mixPending.delete(item.key);
      if (out) cotCacheSet("local", item.target, item.text, out);
      else if (item.token.epoch === mixEpoch) mixFailed.add(item.key);
    }, (err) => {
      const aborted = !!(err && (err.name === "AbortError" || /abort/i.test(String(err))));
      if (aborted && mixOn && item.token.epoch === mixEpoch) {
        mixQueue.unshift(item);                     // 被新消息打断：保留待办，等模型闲下来接着清
        return;
      }
      if (mixPending.get(item.key) === item.token) mixPending.delete(item.key);
      if (item.token.epoch === mixEpoch) mixFailed.add(item.key);
    }).then(() => {
      mixRunning = false;
      if (mixAbort === ctrl) mixAbort = null;
      if (mixOn) mixReconcile();
      mixRun();
    });
  }

  function mixEnqueue(item) {
    const token = { epoch: mixEpoch };
    mixPending.set(item.key, token);
    mixQueue.push({ key: item.key, text: item.text, target: item.target, token: token });
    mixRun();
  }

  function mixBlockStateFor(block) {
    let bs = mixBlockState.get(block);
    if (!bs) {
      bs = { origText: mixBlockText(block), origHTML: block.innerHTML, applied: null };
      mixBlockState.set(block, bs);
    }
    return bs;
  }

  function mixProcessBlock(block, target, bs) {
    if (!bs) bs = mixBlockStateFor(block);
    const text = bs.origText;
    if (!mixNeedsTarget(text, target)) {
      if (bs.applied != null) {
        block.innerHTML = bs.origHTML;
        bs.applied = null;
      }
      return;
    }
    const cached = cotCacheGet("local", target, text);
    if (cached != null && mixValidRewrite(text, cached, target)) { mixSetBlock(block, bs, cached); return; }
    if (bs.applied != null) {
      block.innerHTML = bs.origHTML;
      bs.applied = null;
    }
    const key = cotCacheKey("local", target, text);
    if (mixPending.has(key) || mixFailed.has(key)) return;
    mixEnqueue({ key: key, text: text, target: target });
  }

  function mixReconcile() {
    if (!mixOn) return;
    if (mixReconciling) { mixAgain = true; return; }
    mixReconciling = true;
    try {
      const busy = pageVar("busy");
      if (busy && busy.msg) { mixPause(); return; }   // 模型正在生成：先不抢，等回复结束
      const msgs = pageVar("messages") || [];
      for (const el of document.querySelectorAll("#chat .st-msg--assistant")) {
        const m = msgs[Number(el.dataset.i)];
        const bubble = el.querySelector(".st-bubble");
        if (!m || !bubble) continue;
        const blocks = [...bubble.querySelectorAll(MIX_BLOCK_SEL)].filter((b) => mixBlockEligible(b));
        if (!blocks.length) continue;
        const states = blocks.map((b) => mixBlockStateFor(b));
        const counts = { han: 0, kana: 0, hangul: 0, latin: 0 };
        for (const bs of states) {
          const c = mixCount(bs.origText);
          counts.han += c.han; counts.kana += c.kana; counts.hangul += c.hangul; counts.latin += c.latin;
        }
        const target = mixLangFromCounts(counts);
        if (!target) continue;
        for (let i = 0; i < blocks.length; i++) mixProcessBlock(blocks[i], target, states[i]);
      }
      mixRun();
    } finally {
      mixReconciling = false;
      if (mixAgain) { mixAgain = false; Promise.resolve().then(mixReconcile); }
    }
  }

  function mountCotField() {
    if (document.getElementById("sx-tr-field")) return;
    const drawer = document.getElementById("drawer");
    const body = drawer && drawer.querySelector(".st-drawer__body");
    if (!body) return;
    const actions = body.querySelector(".drawer-actions");

    const field = document.createElement("div");
    field.className = "st-field";
    field.id = "sx-tr-field";

    const label = document.createElement("div");
    label.className = "st-label";
    mark(label, "tr.title");
    const scope = document.createElement("span");
    scope.className = "muted small";
    scope.textContent = " ";
    mark(scope, "tr.scope");
    label.appendChild(scope);
    field.appendChild(label);

    const emojiRow = document.createElement("div");
    emojiRow.className = "toggle-row";
    const emojiWrap = document.createElement("span");
    const emojiTtl = document.createElement("span");
    mark(emojiTtl, "em.toggle");
    const emojiHint = document.createElement("span");
    emojiHint.className = "muted small";
    mark(emojiHint, "em.toggleHint");
    emojiWrap.appendChild(emojiTtl);
    emojiWrap.appendChild(document.createElement("br"));
    emojiWrap.appendChild(emojiHint);
    const emojiToggle = document.createElement("button");
    emojiToggle.className = "st-toggle";
    emojiToggle.type = "button";
    emojiToggle.id = "sx-emoji-toggle";
    emojiToggle.setAttribute("role", "switch");
    emojiToggle.setAttribute("aria-checked", emojiOn ? "true" : "false");
    emojiToggle.setAttribute("aria-label", t("em.toggleLabel"));
    emojiToggle.dataset.sxLabel = "em.toggleLabel";
    emojiRow.appendChild(emojiWrap);
    emojiRow.appendChild(emojiToggle);
    field.appendChild(emojiRow);

    const row = document.createElement("div");
    row.className = "toggle-row";
    const wrap = document.createElement("span");
    const ttl = document.createElement("span");
    mark(ttl, "tr.toggle");
    const hint = document.createElement("span");
    hint.className = "muted small";
    mark(hint, "tr.toggleHint");
    wrap.appendChild(ttl);
    wrap.appendChild(document.createElement("br"));
    wrap.appendChild(hint);
    const toggle = document.createElement("button");
    toggle.className = "st-toggle";
    toggle.type = "button";
    toggle.id = "sx-tr-toggle";
    toggle.setAttribute("role", "switch");
    toggle.setAttribute("aria-checked", cotOn ? "true" : "false");
    toggle.setAttribute("aria-label", t("tr.toggleLabel"));
    toggle.dataset.sxLabel = "tr.toggleLabel";
    row.appendChild(wrap);
    row.appendChild(toggle);
    field.appendChild(row);

    const selects = document.createElement("div");
    selects.style.cssText = "display:flex;gap:8px";
    const providerSel = document.createElement("select");
    providerSel.className = "st-input";
    providerSel.id = "sx-tr-provider";
    providerSel.style.cssText = "flex:1;min-width:0;height:36px";
    providerSel.setAttribute("aria-label", t("tr.provider"));
    providerSel.dataset.sxLabel = "tr.provider";
    [["bing", "Bing"], ["google", "Google"]].forEach(([v, n]) => {
      const o = document.createElement("option");
      o.value = v; o.textContent = n; o.selected = cotProvider === v;
      providerSel.appendChild(o);
    });
    const targetSel = document.createElement("select");
    targetSel.className = "st-input";
    targetSel.id = "sx-tr-target";
    targetSel.style.cssText = "flex:1;min-width:0;height:36px";
    targetSel.setAttribute("aria-label", t("tr.target"));
    targetSel.dataset.sxLabel = "tr.target";
    const autoOpt = document.createElement("option");
    autoOpt.value = "auto";
    mark(autoOpt, "tr.auto");
    autoOpt.selected = cotTarget === "auto";
    targetSel.appendChild(autoOpt);
    [["zh", "中文"], ["en", "English"], ["ja", "日本語"], ["ko", "한국어"], ["de", "Deutsch"],
     ["fr", "Français"], ["es", "Español"], ["pt", "Português"], ["ru", "Русский"], ["he", "עברית"]
    ].forEach(([v, n]) => {
      const o = document.createElement("option");
      o.value = v; o.textContent = n; o.selected = cotTarget === v;
      targetSel.appendChild(o);
    });
    selects.appendChild(providerSel);
    selects.appendChild(targetSel);
    field.appendChild(selects);

    const mixRow = document.createElement("div");
    mixRow.className = "toggle-row";
    const mixWrap = document.createElement("span");
    const mixTtl = document.createElement("span");
    mark(mixTtl, "tr.mix");
    const mixHint = document.createElement("span");
    mixHint.className = "muted small";
    mark(mixHint, "tr.mixHint");
    mixWrap.appendChild(mixTtl);
    mixWrap.appendChild(document.createElement("br"));
    mixWrap.appendChild(mixHint);
    const mixToggle = document.createElement("button");
    mixToggle.className = "st-toggle";
    mixToggle.type = "button";
    mixToggle.id = "sx-tr-mix-toggle";
    mixToggle.setAttribute("role", "switch");
    mixToggle.setAttribute("aria-checked", mixOn ? "true" : "false");
    mixToggle.setAttribute("aria-label", t("tr.mixLabel"));
    mixToggle.dataset.sxLabel = "tr.mixLabel";
    mixRow.appendChild(mixWrap);
    mixRow.appendChild(mixToggle);
    field.appendChild(mixRow);

    body.insertBefore(field, actions || null);

    emojiToggle.addEventListener("click", () => { setEmojiOn(!emojiOn); });
    toggle.addEventListener("click", () => {
      cotOn = !cotOn;
      toggle.setAttribute("aria-checked", cotOn ? "true" : "false");
      cotSave();
    });
    mixToggle.addEventListener("click", () => {
      mixOn = !mixOn;
      mixToggle.setAttribute("aria-checked", mixOn ? "true" : "false");
      writeCotPref();
      if (!mixOn) mixReset();
      mixReconcile();
    });
    providerSel.addEventListener("change", () => {
      cotProvider = providerSel.value === "google" ? "google" : "bing";
      cotSave();
    });
    targetSel.addEventListener("change", () => { cotTarget = targetSel.value || "auto"; cotSave(); });
  }

  function startCot() {
    cotLoad();
    const host = document.getElementById("chat");
    if (!host || cotWatching) return;
    cotWatching = true;
    host.addEventListener("click", (e) => {
      const btn = e.target && e.target.closest ? e.target.closest("[data-sx-tr]") : null;
      if (!btn) return;
      const el = btn.closest(".st-msg");
      const msgs = pageVar("messages") || [];
      const m = el && msgs[Number(el.dataset.i)];
      const state = m && cotStates.get(m);
      if (!state) return;
      if (btn.dataset.sxTr === "toggle") state.showOriginal = !state.showOriginal;
      else if (btn.dataset.sxTr === "retry") state.failed = false;
      cotReconcile();
    });
    new MutationObserver((recs) => {
      for (const r of recs) {
        if (r.type === "characterData") { cotReconcile(); return; }
        for (const n of r.addedNodes) {
          if (n.nodeType === 1 && (n.classList.contains("st-msg") || n.querySelector(".st-msg, .thinking, details.think"))) { cotReconcile(); return; }
        }
        if (r.type === "childList" && r.target && r.target.classList && r.target.classList.contains("thinking")) { cotReconcile(); return; }
      }
    }).observe(host, { childList: true, subtree: true, characterData: true });
    new MutationObserver((recs) => {
      if (!mixOn) return;
      for (const r of recs) {
        if (r.type === "characterData") {
          const p = r.target && r.target.parentElement;
          if (p && p.closest && p.closest(".st-bubble")) { mixReconcile(); return; }
        } else if (r.target && r.target.nodeType === 1) {
          if ((r.target.closest && r.target.closest(".st-bubble")) ||
              (r.target.querySelector && r.target.querySelector(".st-bubble"))) { mixReconcile(); return; }
        }
      }
    }).observe(host, { childList: true, subtree: true, characterData: true });
    document.addEventListener("toggle", (e) => {
      const d = e.target;
      if (d && d.tagName === "DETAILS" && d.classList && d.classList.contains("think")) cotReconcile();
    }, true);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) { if (cotOn) cotReconcile(); if (mixOn) mixReconcile(); }
      else cotCacheFlush();
    });
    window.addEventListener("pagehide", cotCacheFlush);
    cotReconcile();
    mixReconcile();
  }

  // ---------- 会话库写穿到盘上（左栏仍然是页面原生那份） ----------
  const pushed = new Map();        // 会话号 -> 指纹，用来判断这一场变了没有
  const KNOWN_KEY = "sx.known";    // 这台浏览器里有过的会话号，跨刷新记着，用来认出删除
  const MIRROR_MS = 15000;
  let hydrated = false;

  function fingerprint(rec) {
    const msgs = rec.messages || [];
    let n = 0;
    try { n = JSON.stringify(msgs).length; } catch (e) { n = msgs.length; }
    return (rec.time || 0) + ":" + msgs.length + ":" + n;
  }

  function shortHash(text) {
    let h = 0;
    for (let i = 0; i < text.length; i++) { h = (h * 31 + text.charCodeAt(i)) | 0; }
    return Math.abs(h).toString(36);
  }

  function store() {
    if (typeof StrataChatStore === "undefined") return null;
    return StrataChatStore.createChatStore({ onProblem: () => {} });
  }

  function loadKnown() {
    try {
      const v = JSON.parse(localStorage.getItem(KNOWN_KEY) || "[]");
      return Array.isArray(v) ? v : [];
    } catch (e) { return []; }
  }

  function saveKnown(ids) {
    try { localStorage.setItem(KNOWN_KEY, JSON.stringify(ids)); } catch (e) { /* 存不住就这次会话里认删除 */ }
  }

  function post(path, payload, beacon) {
    const body = JSON.stringify(payload);
    if (beacon && navigator.sendBeacon) {
      try { return navigator.sendBeacon(BASE + path, new Blob([body], { type: "application/json" })); }
      catch (e) { /* 退回普通请求 */ }
    }
    return fetch(BASE + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: body })
      .then((r) => r.ok).catch(() => false);
  }

  // 只有在“这台浏览器本来就是空的”时候才从盘上补。以前是逐条补，
  // 结果删掉的会话因为盘上还在，一刷新就被当成丢失又补了回来。

  // 消息下的动作行：第一颗是重答，助手消息的第二颗是改答，都换成图标；回退保留文字
  function dressActions() {
    const rows = document.querySelectorAll(".history-actions");
    for (const row of rows) {
      const btns = row.querySelectorAll(":scope > .st-btn");
      if (!btns.length) continue;
      setActionIcon(btns[btns.length - 1], "i-clock");        // 最后一颗永远是回退
      if (btns.length >= 2) setActionIcon(btns[0], "i-refresh");
      if (btns.length >= 3 && row.closest(".st-msg--assistant")) setActionIcon(btns[1], "i-edit");
    }
  }

  function setActionIcon(btn, id) {
    if (btn.dataset.sxIco === id) return;                 // 已经是这颗就不动它
    btn.dataset.sxIco = id;
    btn.classList.add("sx-ico-btn");
    btn.textContent = "";
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "st-icon");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "/web/sprite.svg#" + id);
    svg.appendChild(use);
    btn.appendChild(svg);
  }

  function watchActions() {
    const host = document.getElementById("chat");
    if (!host) return;
    let queued = false;
    const run = () => {
      if (queued) return;
      queued = true;
      setTimeout(() => { queued = false; try { dressActions(); } catch (e) {} }, 120);
    };
    new MutationObserver(run).observe(host, { childList: true, subtree: true });
    run();
  }


  // 输入框空着就收成一行，有字或带附件就展开
  function watchComposer() {
    const form = document.getElementById("composer");
    const box = document.getElementById("input");
    if (!form || !box) return;
    const sync = () => {
      const att = document.getElementById("attachments");
      const hasAtt = !!(att && !att.hidden && att.children.length);
      const empty = box.value.trim() === "" && !hasAtt;
      if (form.classList.contains("sx-compact") !== empty) form.classList.toggle("sx-compact", empty);
    };
    box.addEventListener("input", sync);
    box.addEventListener("change", sync);
    new MutationObserver(sync).observe(form, { childList: true, subtree: true, attributes: true,
                                               attributeFilter: ["hidden"] });
    sync();
  }


  // 点输入区的空白处就等于点输入框：页面本身没有这个行为，直接点气泡边距、附件条、工具栏空白都不会聚焦。
  // 只处理非交互元素上的点击，按钮、链接、输入框自己、可变内容的点击一律不插手。
  // ---------- 回到最新：右下角一个向下的按钮 ----------
  // 页面自己有「贴底」那套，但人往上翻过一次之后它就不再跟了，模型一直在输出时视线会卡在半截。
  // 这里给一个明确的出口：点一下直达底部，并且从此一直贴着最新内容走（像博客的「回到最新」）。
  let jfFollow = true, jfSelf = 0, jfEl = null;

  function jfScroller() { return document.getElementById("chat-scroll"); }

  function jfGap() {
    const s = jfScroller();
    return s ? s.scrollHeight - s.scrollTop - s.clientHeight : 0;
  }

  function jfPaint() {
    if (!jfEl) return;
    jfEl.hidden = jfGap() <= 40;                  // 已经在底部就不碍事
    jfEl.dataset.follow = jfFollow ? "1" : "0";
  }

  function jfBottom() {
    const s = jfScroller();
    if (!s) return;
    jfSelf = Date.now();                          // 这一下是自己滚的，别当成读者走开
    s.scrollTop = s.scrollHeight;
    jfPaint();
  }

  function jfSetFollow(on) {
    jfFollow = on;
    if (on) jfBottom();
    jfPaint();
  }

  // ---------- 工具截图重画时不闪 ----------
  // 页面的回答是一帧一帧整段重画的（updateAssistant 里 bubble.innerHTML = ...），于是每帧都会造一批新的
  // <img>，src 要等异步取回 blob 之后才赋上：中间那一帧就是「图没像素、高度塌掉」。三张截图连着来的时候
  // 尤其明显，看起来就是闪。这里记住每张图取回来的 src 和宽高比，重画时立刻补上，高度先占住。
  const sxShotSrc = new Map();      // tool-media 路径 -> blob: URL（页面自己取回来的那个）
  const sxShotAr = new Map();       // tool-media 路径 -> 宽 / 高
  const sxShotEl = new Map();       // tool-media 路径 -> 已经解码好的那个 <img>（重画时搬回去用）

  function sxDressShots(root) {
    const imgs = [...(root.querySelectorAll ? root.querySelectorAll("img[data-tool-image]") : [])];
    for (let img of imgs) {
      const key = img.dataset.toolImage;
      if (!key) continue;
      // 把上次那个已经解码好的 <img> 搬回这一个位置：换元素不等于丢位图，这一帧就不会白一下
      const old = sxShotEl.get(key);
      if (old && old !== img && !old.isConnected) {
        img.replaceWith(old);
        img = old;
        if (!img.dataset.sxWatch) { /* 下面统一挂 */ }
      }
      sxShotEl.set(key, img);
      const known = sxShotSrc.get(key);
      if (known && img.src !== known) img.src = known;               // 同步补上，别等那一帧空着
      const ar = sxShotAr.get(key);
      if (ar) img.style.aspectRatio = String(ar);                    // 先占住高度，图解码完不再跳
      if (known && !ar) sxShotAr.set(key, 0);                        // 占位：正在量
      if (!img.dataset.sxWatch) {
        img.dataset.sxWatch = "1";
        img.addEventListener("load", () => {
          if (img.naturalWidth && img.naturalHeight) {
            sxShotAr.set(key, img.naturalWidth / img.naturalHeight);
            if (img.src) sxShotSrc.set(key, img.src);
          }
        }, { once: true });
      }
      if (img.src) sxShotSrc.set(key, img.src);
    }
  }

  // ---------- 图标不闪：把 sprite 里的 <use> 换成真图元 ----------
  // 页面每一帧整段重画回答，每帧都会造一批新的 <svg><use href="web/sprite.svg#i-tool">。Chromium 解析外部
  // <use> 是异步的：新造的那个这一帧还是空的，下一帧才画出来——卡片左边那把扳手就变成一帧有一帧没有。
  // 这里把 sprite 读进来一次，重画时把 <use> 直接换成符号里的路径，等于不再有那一次异步解析。
  const sxIcons = new Map();               // i-tool -> { viewBox, fill, html }
  let sxIconAt = 0;

  function sxLoadSprite() {
    if (sxIcons.size || Date.now() - sxIconAt < 5000) return;
    sxIconAt = Date.now();
    fetch("web/sprite.svg", { cache: "force-cache" })
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error("sprite unavailable"))))
      .then((text) => {
        const doc = new DOMParser().parseFromString(text, "image/svg+xml");
        doc.querySelectorAll("symbol[id]").forEach((sym) => {
          sxIcons.set(sym.id, { viewBox: sym.getAttribute("viewBox") || "0 0 24 24",
                                fill: sym.getAttribute("fill") || "none",
                                html: sym.innerHTML });
        });
        sxDressIcons(document.getElementById("chat"));
      })
      .catch(() => { /* 拿不到就维持原样，图标照旧用 <use> */ });
  }

  function sxDressIcons(root) {
    if (!root || !root.querySelectorAll) return;
    if (!sxIcons.size) { sxLoadSprite(); return; }   // sprite 还没到手（或上次没拿到）：催一次，到了再补
    for (const use of root.querySelectorAll("svg > use")) {
      const href = use.getAttribute("href") || use.getAttribute("xlink:href") || "";
      const id = href.split("#").pop();
      const sym = sxIcons.get(id);
      if (!sym) continue;
      const svg = use.parentNode;
      if (!svg || svg.dataset.sxIcon === id) continue;
      svg.dataset.sxIcon = id;
      if (!svg.getAttribute("viewBox")) svg.setAttribute("viewBox", sym.viewBox);
      if (!svg.getAttribute("fill")) svg.setAttribute("fill", sym.fill);
      svg.innerHTML = sym.html;            // 直接是路径，不再等外部引用解析
    }
  }

  function mountJump() {
    if (document.getElementById("sx-jump")) return;
    const s = jfScroller();
    if (!s) return;

    const style = document.createElement("style");
    style.id = "sx-jump-style";
    style.textContent = `
      .sx-jump { position: fixed; right: 26px; bottom: calc(104px + env(safe-area-inset-bottom, 0px));
        width: 40px; height: 40px; display: grid; place-items: center; z-index: 60;
        border-radius: 50%; cursor: pointer; color: var(--st-ink, #1c1c1c);
        background: var(--st-surface, #fff); border: 1px solid var(--st-line, rgba(0,0,0,.14));
        box-shadow: 0 6px 20px rgba(0, 0, 0, .18); transition: transform .12s ease, box-shadow .12s ease; }
      .sx-jump:hover { transform: translateY(-1px); box-shadow: 0 9px 24px rgba(0, 0, 0, .24); }
      .sx-jump:active { transform: translateY(0); }
      .sx-jump[hidden] { display: none; }
      .sx-jump[data-follow="1"] { color: var(--st-accent, #2f8f5b);
        border-color: var(--st-accent, #2f8f5b); }
      @media (max-width: 760px) { .sx-jump { right: 14px; bottom: calc(88px + env(safe-area-inset-bottom, 0px)); } }
    `;
    document.head.appendChild(style);

    const btn = document.createElement("button");
    btn.id = "sx-jump";
    btn.type = "button";
    btn.className = "sx-jump";
    btn.hidden = true;
    btn.innerHTML = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true">' +
                    '<path d="M6 10l6 6 6-6" fill="none" stroke="currentColor" stroke-width="2.2" ' +
                    'stroke-linecap="round" stroke-linejoin="round"/></svg>';
    btn.setAttribute("aria-label", t("jump.aria"));
    btn.dataset.sxLabel = "jump.aria";
    btn.addEventListener("click", () => jfSetFollow(true));
    document.body.appendChild(btn);
    jfEl = btn;

    // 读者自己动才松开跟随：滚轮往上、手指往上、PageUp/上箭头、或者拖着滚动条往下拽。
    // 不能拿「内容变矮导致 scrollTop 被浏览器往下钳」来判——回答是一帧帧整段重画的，
    // 每帧都可能有那么一瞬变矮，那样会把自己误判成人往上看。
    const letGo = () => { jfFollow = false; jfPaint(); };
    s.addEventListener("wheel", (e) => { if (e.deltaY < 0) letGo(); }, { passive: true });
    s.addEventListener("touchmove", letGo, { passive: true });
    s.addEventListener("keydown", (e) => {
      if (["PageUp", "ArrowUp", "Home"].includes(e.key)) letGo();
    });
    let dragging = false;
    s.addEventListener("pointerdown", () => { dragging = true; }, { passive: true });
    document.addEventListener("pointerup", () => { dragging = false; }, { passive: true });
    document.addEventListener("pointercancel", () => { dragging = false; }, { passive: true });
    s.addEventListener("scroll", () => {
      if (dragging && jfGap() > 40) jfFollow = false;                  // 拖滚动条回去看旧的
      else if (!dragging && Date.now() - jfSelf > 150 && jfGap() <= 8) jfFollow = true;
      jfPaint();
    }, { passive: true });

    // 内容一变就贴回底部（只在跟着的时候）：流式输出、工具卡片、图片加载都算
    const follow = () => { if (jfFollow) jfBottom(); else jfPaint(); };
    const chat = document.getElementById("chat");
    if (chat) {
      sxDressShots(chat);                       // 先把这一帧新造出来的截图补上 src 与宽高比
      sxDressIcons(chat);                       // 图标也别等异步解析，当帧就画出来
      new MutationObserver(() => { sxDressShots(chat); sxDressIcons(chat); follow(); })
        .observe(chat, { childList: true, subtree: true, characterData: true });
      // 工具截图是异步来的：先把 <img> 插进来、取回 blob 之后才赋值 src，高度是在这之后才长出来的，
      // 期间一个 DOM 变更都没有。所以图片加载、以及内容盒子变高，都要单独盯一眼。
      chat.addEventListener("load", follow, true);
      if (typeof ResizeObserver === "function") new ResizeObserver(follow).observe(chat);
    }
    if (typeof ResizeObserver === "function") new ResizeObserver(follow).observe(s);
    // 兜底：跟着的时候每 200 毫秒对一次底。布局还会被字体、图片解码、工具卡片展开这些东西推高，
    // 那些变化不一定有 DOM 事件可等；这一步只有一个 scrollTop 读取，很便宜。
    setInterval(() => {
      if (document.hidden || !jfFollow) return;
      if (jfGap() > 2) jfBottom(); else jfPaint();
    }, 200);

    // 自己发消息时自然要贴着底部走
    document.addEventListener("click", (e) => {
      if (e.target.closest && e.target.closest("#send-btn")) jfSetFollow(true);
    }, true);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && e.target && e.target.id === "input") jfSetFollow(true);
    }, true);

    jfPaint();
  }

  function clickToFocus() {
    const form = document.getElementById("composer");
    const box = document.getElementById("input");
    if (!form || !box) return;
    form.addEventListener("click", (e) => {
      const t = e.target;
      if (!t || !t.closest) return;
      if (t.closest("button, a, label, input, textarea, select, [contenteditable], .st-hist__item")) return;
      if (document.activeElement === box) return;
      box.focus();
      try {
        const n = box.value.length;
        box.setSelectionRange(n, n);          // 焦点落在末尾，接着打字
      } catch (err) { /* 非文本框：只是聚焦 */ }
    });
  }


  // 粘贴图片：页面自己的 paste 只挂在 #input 上，焦点在侧栏、消息区或点了空白处时收不到。
  // 这里在文档上补一层，只接剪贴板里的图片，转成 File 后走页面原本的附件路径（input#file 的 change，
  // 那是附件按钮和拖放共用的一条路），拿不到图片就把事件原样留给页面，文本粘贴不受影响。
  function pastedImages(e) {
    const dt = e.clipboardData;
    if (!dt) return [];
    const out = [];
    const items = dt.items || [];
    for (let i = 0; i < items.length; i++) {
      const it = items[i];
      if (it.kind !== "file" || String(it.type).indexOf("image/") !== 0) continue;
      const f = it.getAsFile();
      if (f) out.push(f);
    }
    if (out.length) return out;
    const files = dt.files || [];
    for (let i = 0; i < files.length; i++) if (String(files[i].type).indexOf("image/") === 0) out.push(files[i]);
    return out;
  }

  function attachFiles(files) {
    const dt = new DataTransfer();
    for (const f of files) dt.items.add(f);
    const picker = document.getElementById("file");   // 附件按钮用的那个隐藏 input
    if (picker) {
      try {
        picker.files = dt.files;
        picker.dispatchEvent(new Event("change"));
        return true;
      } catch (e) { /* 落到合成 drop */ }
    }
    const form = document.getElementById("composer");
    if (!form || typeof DragEvent !== "function") return false;
    form.dispatchEvent(new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true }));
    return true;
  }

  function watchPaste() {
    document.addEventListener("paste", (e) => {
      const chat = document.getElementById("view-chat");
      if (chat && chat.hidden) return;                       // 不在聊天页就不插手
      const target = e.target;
      const tag = target && target.tagName;
      const other = target && target.id !== "input" &&
                    (tag === "TEXTAREA" || tag === "INPUT" || target.isContentEditable);
      if (other) return;                                     // 搜索框、抽屉里的输入框照常粘文本
      if (!document.getElementById("composer") || !document.getElementById("attachments")) return;
      const files = pastedImages(e);
      if (!files.length) return;                             // 只粘文字：不接管
      if (e.defaultPrevented) return;                        // 焦点在 #input 时页面已经处理过
      const box = document.getElementById("attachments");
      const before = box.children.length;
      if (!attachFiles(files)) return;
      e.preventDefault();                                    // 图已经接下了，别再让文本框自己收一遍
      setTimeout(() => {                                     // 附件真出来了才把光标放回输入框
        if (box.children.length > before) {
          const input = document.getElementById("input");
          if (input) input.focus();
        }
      }, 150);
    });
  }


  // 把模型开关搬进 Monitor 的模型状态卡；顶栏只留主题开关
  function moveModelButton() {
    const btn = document.getElementById("unload-btn");
    const head = document.querySelector(".state-card__head");
    if (!btn || !head || head.contains(btn)) return;
    head.appendChild(btn);
  }


  // ---------- Chat 设置按钮搬进页签条 ----------
  // 它不是页签：不给 role=tab、不动 .st-tab 类，页面按 .st-tab 绑的点击与选中状态都碰不到它。
  // 放进 .st-tabs 就是跟着页签容器一道搬（页头 / 侧栏底部 / 左下窄轨）。
  function moveSamplingBtn() {
    const btn = document.getElementById("sampling-btn");
    const tabs = document.querySelector(".st-tabs");
    if (!btn || !tabs || btn.parentElement === tabs) return;
    const about = document.getElementById("tab-btn-about");
    if (about && about.parentElement === tabs) about.after(btn);
    else tabs.appendChild(btn);
  }


  // ---------- 窄屏：Chat 列表那颗按钮离开侧栏头，变成一颗悬浮按钮 ----------
  // 窄屏上侧栏整个人挪到视口外面（CSS 里干），按钮得挂到外面才看得见；点它还是页面自己那个 onclick。
  const NARROW_PX = 760;                       // 跟页面切侧栏的断点一致（chats-ui.js 里默认收起用的就是它）
  const narrowed = () => matchMedia(`(max-width: ${NARROW_PX}px)`).matches;

  function placeToggle() {
    const btn = document.getElementById("sidebar-toggle");
    if (!btn) return;
    if (narrowed()) {
      let fab = document.getElementById("sx-fab");
      if (!fab) {
        fab = document.createElement("div");
        fab.id = "sx-fab";
        document.body.appendChild(fab);
      }
      if (btn.parentElement !== fab) fab.appendChild(btn);
      // 不在聊天页、或者设置抽屉盖上来的时候，按钮该让位。
      // 注意：侧栏收起正是按钮要出现的时候（它就是去开侧栏的），别跟着 side.hidden 一起藏；
      // 页面 CSS 里有 `[hidden] { display: none !important; }`，一旦挂上 hidden 就再也显示不出来。
      const chat = document.getElementById("view-chat");
      const drawer = document.getElementById("drawer");
      setProp(fab, "hidden", (!!chat && chat.hidden) ||
        (!!drawer && drawer.dataset.open === "true"));
    } else {
      const fab = document.getElementById("sx-fab");
      if (fab) setProp(fab, "hidden", false);
      const head = document.querySelector("#sidebar .sidebar-head");
      if (head && btn.parentElement !== head) head.insertBefore(btn, head.firstChild);
    }
  }

  // ---------- 品牌链接：从页头拿掉，改成 About 里的一张卡片 ----------
  function moveBrand() {
    const brand = document.querySelector("a.st-header__brand");
    if (brand) brand.remove();                              // 顶栏那个太容易误触
    const about = document.querySelector("#view-about .about");
    if (!about || about.querySelector(".sx-brand")) return;
    const card = document.createElement("a");
    card.className = "st-card sx-brand";
    card.href = "https://github.com/Niko1221/Strata";
    card.target = "_blank";
    card.rel = "noopener noreferrer";
    const ttl = document.createElement("span");
    ttl.className = "card-title";
    mark(ttl, "brand.title");
    const desc = document.createElement("p");
    desc.className = "muted small";
    mark(desc, "brand.desc");
    const go = document.createElement("span");
    go.className = "sx-brand__go";
    go.setAttribute("aria-hidden", "true");
    go.textContent = "↗";
    card.append(ttl, desc, go);
    about.insertBefore(card, about.firstChild);         // 放第一张：沉到最底下要点开 About 再滚一大截
  }


  // 视图页签跟着侧栏走：侧栏显示就沉到底部，整个关掉就落到左下角的窄轨
  let tabRail = null;
  let tabsPlaced = false;         // 第一次落位是启动，不演 FLIP：首帧就飞一趟会被看成刷新时扑了一下

  // ---------- Experts 页签只留图标 ----------
  // 这一颗的 <span>Experts</span> 没有 data-i18n，所以页签的「只留图标」规则盖不住它，中文界面里它也是英文。
  // 直接把这个 span 去掉，图标留在原地；页签本身、hidden 与点击行为都不动。
  function trimExpertsLabel() {
    const tab = document.getElementById("tab-btn-experts");
    if (!tab || !tab.querySelector("span")) return;
    const spans = tab.querySelectorAll("span");
    for (const s of spans) {
      if (s.parentElement === tab) s.remove();
    }
  }

  // ---------- 过渡：页签在页头与窄轨之间搬家用 FLIP ----------
  // 页面的流式重画不掺和：只在这个节点换爹的那一下跑一次，180ms 内自己收尾，不排定时器。
  const SX_MOTION = (k) => matchMedia(`(prefers-reduced-motion: ${k})`).matches;
  const TAB_MOVE = 180;
  const SX_EASE = "cubic-bezier(.2, .7, .2, 1)";
  let tabAnims = [];

  function tabBefore(tabs) {
    const b = tabs.getBoundingClientRect();
    const kids = [];
    for (const el of tabs.children) {
      const r = el.getBoundingClientRect();
      if (r.width || r.height) kids.push({ el, x: r.left, y: r.top });
    }
    return { x: b.left, y: b.top, kids };
  }

  function tabAfter(first, tabs) {
    for (const a of tabAnims) a.cancel();          // 连点不堆：上一段先撕掉，新的一段从眼前这一帧起
    tabAnims = [];
    if (!first || SX_MOTION("reduce")) return;
    const b = tabs.getBoundingClientRect();
    const dx = first.x - b.left, dy = first.y - b.top;
    if (!dx && !dy) return;
    const run = { duration: TAB_MOVE, easing: SX_EASE };
    tabAnims.push(tabs.animate([
      { transform: `translate(${dx}px, ${dy}px)` }, { transform: "translate(0px, 0px)" }], run));
    for (const k of first.kids) {
      const r = k.el.getBoundingClientRect();
      // 容器自己也在平移，把容器那段减掉，按钮才从原位置笔直滑到新位置
      const ox = k.x - r.left - dx, oy = k.y - r.top - dy;
      if (!ox && !oy) continue;
      tabAnims.push(k.el.animate([
        { transform: `translate(${ox}px, ${oy}px)` }, { transform: "translate(0px, 0px)" }], run));
    }
  }

  // ---------- 过渡：侧栏出现 / 收起 ----------
  // 页面用 `$("sidebar").hidden = !on` 硬切（hidden 就是 display:none）。只在这个元素上拦一层 hidden：
  // 读到的仍是页面要的逻辑值，写的时候先滑完再真的 display:none，收完不占位，也不改页面自己的布局。
  const SIDE_MOVE = 180;
  let sideAnim = null, sideGen = 0;

  function installSidebarSlide() {
    const side = document.getElementById("sidebar");
    if (!side || side.dataset.sxSlide === "1") return;
    const desc = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "hidden");
    if (!desc || !desc.get || !desc.set) return;
    side.dataset.sxSlide = "1";
    let want = desc.get.call(side);
    const real = (v) => desc.set.call(side, v);
    const live = () => {                            // 动画被打断时从眼前这一帧接着走
      const cs = getComputedStyle(side);
      const m = cs.transform && cs.transform !== "none" ? new DOMMatrixReadOnly(cs.transform) : null;
      return { x: m ? m.m41 : 0, opacity: +cs.opacity || 1, ml: parseFloat(cs.marginLeft) || 0 };
    };

    Object.defineProperty(side, "hidden", {
      configurable: true,
      enumerable: true,
      get() { return want; },
      set(v) {
        v = !!v;
        if (v === want) return;
        want = v;
        sideGen += 1;
        const gen = sideGen;
        const shown = !desc.get.call(side);
        const from = shown ? live() : null;
        if (sideAnim) { sideAnim.cancel(); sideAnim = null; }
        if (v) {
          if (!shown || SX_MOTION("reduce") || !side.animate) { real(true); return; }
          const w = Math.round(side.getBoundingClientRect().width) || 260;
          placeTabs();                              // 页签同时搬去窄轨，不等滑完再跳
          sideAnim = side.animate([
            { transform: `translateX(${from.x}px)`, opacity: from.opacity, marginLeft: `${from.ml}px` },
            { transform: `translateX(-${w}px)`, opacity: 0, marginLeft: `-${w}px` },
          ], { duration: SIDE_MOVE, easing: SX_EASE, fill: "forwards" });
          sideAnim.onfinish = () => {
            if (gen !== sideGen) return;
            const a = sideAnim;
            sideAnim = null;
            real(true);                             // 先落成 display:none，再撕动画，免得闪一帧原位
            if (a) a.cancel();
          };
        } else {
          real(false);
          if (SX_MOTION("reduce") || !side.animate) { placeTabs(); return; }
          const w = Math.round(side.getBoundingClientRect().width) || 260;
          const at = shown && from ? from : { x: -w, opacity: 0, ml: -w };
          sideAnim = side.animate([
            { transform: `translateX(${at.x}px)`, opacity: at.opacity, marginLeft: `${at.ml}px` },
            { transform: "translateX(0px)", opacity: 1, marginLeft: "0px" },
          ], { duration: SIDE_MOVE, easing: SX_EASE, fill: "backwards" });
          sideAnim.onfinish = () => { if (gen === sideGen) sideAnim = null; };
          // 动画已经生效，这时量到的位置才是页签的落脚点；连点时属性没变、MO 不会来，这里补一次
          placeTabs();
        }
      },
    });
  }

  function placeTabs() {
    const tabs = document.querySelector(".st-tabs");
    const side = document.getElementById("sidebar");
    if (!tabs || !side) return;
    trimExpertsLabel();
    moveSamplingBtn();
    placeToggle();
    if (!tabRail) {
      tabRail = document.createElement("div");
      tabRail.id = "sx-tabrail";
      document.body.appendChild(tabRail);
    }
    // 只有在聊天页、且侧栏显示的时候才把页签放进侧栏；其它情形一律落到窄轨上
    const chatView = document.getElementById("view-chat");
    const onChat = !chatView || !chatView.hidden;
    // 窄屏上侧栏收起（data-open=false）就不算显示：它整个人在视口外，页签进去也看不见
    const inSidebar = onChat && !side.hidden && !(narrowed() && side.dataset.open === "false");
    const target = inSidebar ? side : tabRail;
    const moving = tabs.parentElement !== target;
    const first = moving ? tabBefore(tabs) : null;
    setProp(tabRail.style, "display", inSidebar ? "none" : "flex");   // 先亮窄轨，再量新位置
    if (moving) target.appendChild(tabs);
    if (moving && tabsPlaced) tabAfter(first, tabs);   // 侧栏自己也在滑的时候不用躲：收尾时两边同时归位，轨迹接得上
    tabsPlaced = true;
  }


  // 检索结果：把工具输出里那串编号列表画成来源卡
  function parseSearchResult(text) {
    const lines = String(text || "").split("\n");
    if (!/^检索词[:：]/.test((lines[0] || "").trim())) return null;
    const items = [];
    let cur = null;
    for (const raw of lines.slice(1)) {
      const line = raw.replace(/\r$/, "");
      const head = line.match(/^\s*(\d+)\.\s*(.+\S)\s*$/);
      if (head) { cur = { n: +head[1], title: head[2], url: "", snippet: "" }; items.push(cur); continue; }
      if (!cur) continue;
      const t = line.trim();
      if (!t) continue;
      if (!cur.url && /^https?:\/\//i.test(t)) { cur.url = t; continue; }
      if (!cur.snippet) cur.snippet = t;
    }
    return items.length ? { count: items.length, items } : null;
  }

  function buildSourceCard(parsed, query) {
    const card = document.createElement("div");
    card.className = "sx-src";
    const head = document.createElement("div");
    head.className = "sx-src__head";
    const n = document.createElement("span");
    n.className = "n";
    n.textContent = t("src.count").replace("{n}", parsed.count);
    head.appendChild(n);
    if (query) {
      const q = document.createElement("span");
      q.className = "q";
      q.textContent = query;
      head.appendChild(q);
    }
    const ch = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    ch.setAttribute("class", "st-icon st-icon--sm ch");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "web/sprite.svg#i-chevron");
    ch.appendChild(use);
    head.appendChild(ch);
    head.addEventListener("click", () => {
      card.dataset.open = card.dataset.open === "1" ? "0" : "1";
    });
    card.appendChild(head);
    const list = document.createElement("div");
    list.className = "sx-src__list";
    parsed.items.forEach((it) => {
      const row = document.createElement("div");
      row.className = "sx-src__item";
      const no = document.createElement("span");
      no.className = "no";
      no.textContent = String(it.n);
      row.appendChild(no);
      const box = document.createElement("div");
      const a = document.createElement("a");
      a.href = it.url || "#";
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.textContent = it.title;
      box.appendChild(a);
      if (it.snippet) {
        const sn = document.createElement("span");
        sn.className = "sn";
        sn.textContent = it.snippet;
        box.appendChild(sn);
      }
      row.appendChild(box);
      list.appendChild(row);
    });
    card.appendChild(list);
    return card;
  }

  // 有新的 DOM（新消息、新工具卡、切换会话）才扫一遍：日志变一点就置个脏标记，扫描交给心跳那一帧
  let srcDirty = true;

  function tickSources() {
    if (!srcDirty) return;
    srcDirty = false;
    dressSources();
  }

  function dressSources() {
    const blocks = document.querySelectorAll("details.tool-call:not([data-sx-src])");
    for (const box of blocks) {
      if (box.dataset.sxSrc) continue;
      const name = box.querySelector(".tool-call__name");
      if (!name || !/search/i.test(name.textContent || "")) continue;
      const pres = box.querySelectorAll("pre.tool-call__pre");
      if (pres.length < 2) continue;
      const text = pres[pres.length - 1].textContent;
      const parsed = parseSearchResult(text);
      if (!parsed) continue;
      const q = (String(text).split("\n")[0] || "").replace(/^检索词[:：]\s*/, "").replace(/，共\s*\d+\s*条[:：]?\s*$/, "");
      box.dataset.sxSrc = "1";
      const body = box.querySelector(".st-collapse__body") || box;
      body.insertBefore(buildSourceCard(parsed, q), body.firstChild);
      const raw = pres[pres.length - 1];              // 原始文本折起来，卡片代替它
      raw.dataset.sxHidden = "1";
      const lbl = raw.previousElementSibling;
      if (lbl && lbl.classList.contains("tool-call__label")) lbl.dataset.sxHidden = "1";
    }
  }


  async function hydrateOnce() {
    const st = store();
    if (!st || !(await st.start())) { hydrated = true; return; }
    let local = [];
    try { local = await st.all(); } catch (e) { hydrated = true; return; }
    hydrated = true;
    if (local.length) { saveKnown(local.map((c) => c.id)); return; }
    if (loadKnown().length) return;          // 曾经有过会话、现在空了：那是人删的，不补

    let disk = [];
    try { disk = await diskChats(); } catch (e) { return; }
    let restored = 0;
    const ids = [];
    for (const c of disk) {
      try {
        const rec = await (await fetch(BASE + "/chat?id=" + encodeURIComponent(c.id), { cache: "no-store" })).json();
        if (rec && Array.isArray(rec.messages) && rec.messages.length) {
          st.put({ id: rec.id, title: rec.title || "", time: rec.time || Date.now(), messages: rec.messages });
          ids.push(rec.id);
          restored++;
        }
      } catch (e) { /* 这一条补不了就跳过 */ }
    }
    if (!restored) return;
    saveKnown(ids);
    let seen = null;
    try { seen = sessionStorage.getItem("sx-hydrated"); } catch (e) { /* 无痕窗口没有会话存储 */ }
    if (!seen) {
      try { sessionStorage.setItem("sx-hydrated", "1"); } catch (e) { /* 只刷一次 */ }
      setTimeout(() => location.reload(), 600);          // 左栏是启动时画的，补完刷一次才看得见
    }
  }

  async function diskChats() {
    const r = await fetch(BASE + "/chats", { cache: "no-store" });
    const d = await r.json();
    return d.chats || [];
  }

  async function mirrorOnce(beacon) {
    const batch = [];
    const st = store();
    let localIds = null;
    let singleId = null;
    try {
      if (st && (await st.start())) {
        const all = await st.all();
        localIds = all.map((c) => c.id);
        for (const c of all) {
          if (!(c.messages || []).length) continue;      // 刚点新建、还没说话的空场次不用落盘
          const fp = fingerprint(c);
          if (pushed.get(c.id) === fp) continue;
          pushed.set(c.id, fp);
          batch.push({ id: c.id, title: c.title || "", time: c.time || 0, messages: c.messages || [] });
        }
      }
      const single = localStorage.getItem("strata.chat");     // 列表关着时页面把这一场放这里
      if (single) {
        const msgs = JSON.parse(single);
        if (Array.isArray(msgs) && msgs.length) {
          const first = ((msgs.find((m) => m && m.role === "user") || {}).text || "");
          singleId = "single-" + shortHash(first);
          const rec = { id: singleId, title: first.split("\n")[0].slice(0, 60), time: 0, messages: msgs };
          const fp = fingerprint(rec);
          if (pushed.get(singleId) !== fp) { pushed.set(singleId, fp); batch.push(rec); }
        }
      }
    } catch (e) { return; }

    if (batch.length) {
      const ok = await post("/mirror", { chats: batch }, beacon);
      if (!ok) batch.forEach((c) => pushed.delete(c.id));     // 没推上去，下次再试
    }

    if (localIds === null) return;                            // 读不到库，就不判断删除
    if (!localIds.length && singleId) return;                 // 单聊模式，别把列表那份当成删光
    const known = loadKnown();
    const gone = known.filter((id) => id !== singleId && localIds.indexOf(id) < 0);
    if (gone.length) {
      const ok = await post("/forget", { ids: gone }, beacon);
      if (ok) pushed.delete && gone.forEach((id) => pushed.delete(id));
    }
    saveKnown(singleId ? localIds.concat([singleId]) : localIds);
  }

  // 抽屉里的两块都靠它挂上去，抽屉晚一点就绪也能补上
  function watchDrawer() {
    const mount = () => { mountAppearanceField(); mountPromptField(); mountDangerField(); mountPluginField(); mountCotField(); };
    mount();
    const mo = new MutationObserver(() => {
      if (document.getElementById("sx-ap-field") && document.getElementById("sx-sp-field")) {
        mo.disconnect();
        return;
      }
      mount();
    });
    mo.observe(document.getElementById("drawer") || document.body, { childList: true, subtree: true });
  }

  // 模型在轮数用尽后有时会把工具调用按模板写进正文，页面上就是一段 <tool_call> 文本。
  // 这里把它收成一行说明，原文留在 title 里可以悬停查看。
  let leakTimer = null;

  function cleanLeakedMarkup() {
    const note = t("leak.note");
    document.querySelectorAll(".st-bubble").forEach((bubble) => {
      const html = bubble.innerHTML;
      if (html.indexOf("&lt;tool_call&gt;") < 0) return;
      let hidden = 0;
      const cleaned = html.replace(/&lt;tool_call&gt;[\s\S]*?&lt;\/tool_call&gt;/g, (whole) => {
        hidden++;
        return '<span class="sx-leak" title="' + whole.replace(/"/g, "&quot;") + '">' + note + "</span>";
      });
      if (hidden) bubble.innerHTML = cleaned;
    });
  }

  function watchLeaks() {
    const log = document.getElementById("log") || document.body;
    new MutationObserver(() => {
      srcDirty = true;                                   // 日志变了：下一帧心跳顺便看看有没有新的来源卡
      if (leakTimer) clearTimeout(leakTimer);
      leakTimer = setTimeout(cleanLeakedMarkup, 500);      // 等这一帧画完再动，避免和页面的重绘抢
    }).observe(log, { childList: true, subtree: true, characterData: true });
    cleanLeakedMarkup();
  }

  // ---------- 收掉输入框左下角的下载入口 ----------
  // 页面的导出逻辑挂在 #export-btn 的 onclick 上（app.js 末尾）。这里只为兼容保留了原来的函数引用（window.sxExportChat），
  // 插件自己的导出（多选下载）已经改成自己拼 Markdown，不再调它、也不再动页面的 messages。
  function hideExport() {
    const btn = document.getElementById("export-btn");
    if (!btn) return;
    if (typeof btn.onclick === "function" && typeof window.sxExportChat !== "function") {
      window.sxExportChat = btn.onclick;
    }
    btn.style.display = "none";
    btn.hidden = true;
    btn.tabIndex = -1;
    btn.setAttribute("aria-hidden", "true");
    btn.dataset.sxHidden = "1";
  }

  // ---------- 会话自动重命名 ----------
  // 每轮回答结束后，取最近几条消息片段，让本地模型起一个短标题（临时请求，不进会话历史）。
  // 亲手改过名的会话永久不动（判定见 autoName 里那几行）。只写页面自己的库：chatStore.put(H.cleanChat(chat)) + renderSidebar()。
  const AUTO_MAX = 20;                    // 标题最长 20 个字（模型失败时的本地兜底用）
  const AUTO_KEY = "sx.autoname";         // 会话号 -> 我上次写下的标题；"\u0000" 表示这一场人亲自改过
  const AUTO_MANUAL = "\u0000";
  let autoTimer = null, autoNameTimer = null, autoAbort = null, autoSeq = 0, autoLastSig = "";

  // 页面顶层的 const/let（chats、chat、chatStore、messages、listOn……）不在 window 上，
  // 但和这里同一个全局词法环境，用间接 eval 取名字最省事；取不到就返回 undefined，绝不抛。
  function pageVar(name) {
    try { return (0, eval)(name); } catch (e) { return undefined; }
  }

  function autoBook() {
    try {
      const v = JSON.parse(localStorage.getItem(AUTO_KEY) || "{}");
      return v && typeof v === "object" ? v : {};
    } catch (e) { return {}; }
  }
  function autoRemember(id, title) {
    const book = autoBook();
    if (title == null) delete book[id]; else book[id] = title;
    try { localStorage.setItem(AUTO_KEY, JSON.stringify(book)); } catch (e) { /* 存不住就只在这次页面里算 */ }
  }

  // 开头的客套、结尾的客套去掉，换行与连续空白压成一个空格，尾部标点掐掉
  const AUTO_LEAD = [
    /^(?:hi|hey|hello|yo|good (?:morning|afternoon|evening))\b[\s,!.?:;-]*/i,
    /^(?:please|pls|plz)\b[\s,!.?:;-]*/i,
    /^(?:(?:can|could|would|will) you|help me|tell me|show me|explain|i want|i'd like|i need)\b[\s,]*/i,
    /^(?:你好|您好|早上好|下午好|晚上好|嗨|哈喽|哈啰|在吗|请问|请教|麻烦你|麻烦|请帮我|帮我|帮忙|我想问|我想|我想要|我需要|能不能|可不可以|能否|请)/,
    /^(?:嗯|呃|那个|就是)[\s,，。、]*/,
    // 英文的虚词开头掐掉：标题落在关键词上（how the expert cache works -> expert cache works）
    /^(?:how|what|why|when|where|which|who|is|are|was|were|does|do|did|should|the|a|an|and|but|so|also|just|now|then|about)\b[\s]*/i,
  ];
  const AUTO_TAIL = /[\s,，。.、;；:：!！?？~～…·-]+$/;
  const AUTO_PUNCT = /^[\s,，。.、;；:：!！?？~～…·-]+/;      // 客套去掉后会留下开头的句读
  const AUTO_THANKS = /^(?:谢谢|多谢|thanks|thank you)[\s,，。.!！]*/i;

  function autoTidy(text) {
    let s = String(text == null ? "" : text).replace(/\r\n?/g, "\n")
      .replace(/^\s*(?:[*#>\-]+\s*|\d+[.)]\s+)/gm, " ").replace(/\s+/g, " ").trim();
    for (let i = 0; i < 5; i++) {
      const before = s;
      for (const re of AUTO_LEAD) s = s.replace(re, "");
      s = s.replace(AUTO_THANKS, "");
      s = s.replace(AUTO_PUNCT, "").replace(AUTO_TAIL, "").trim();
      if (s === before) break;
    }
    return s;
  }

  // 太长就截断：先看前半段里有没有句读，断在句读上比断在字中间好读；
  // 否则英文断在词尾（不加省略号），中文按字断（加省略号，告诉人这是半句）
  function autoClip(s, max) {
    const chars = Array.from(s);
    if (chars.length <= max) return s;
    const win = chars.slice(0, max + 2).join("");
    const clause = win.match(/^(.{4,}?)[，。；：！？,;:!?]/);
    if (clause && Array.from(clause[1]).length <= max) return clause[1].trim();
    const head = chars.slice(0, max - 1).join("").trim();
    if (/^[\x00-\x7f]+$/.test(head)) {
      const sp = head.lastIndexOf(" ");
      if (sp >= Math.floor(max * 0.5)) return head.slice(0, sp).trim();
    }
    return head + "…";
  }

  // 中日韩的字一个字顶一个词，20 个够；纯英文 20 个字符只够两三个词，给到 34 才看得懂
  const autoCjk = (s) => /[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/.test(s);

  function autoTitle(msgs) {
    const texts = [];
    for (const m of msgs || []) {
      if (!m || m.role !== "user") continue;
      const s = autoTidy(m.text);
      if (s) texts.push(s);                   // 只有图/文件没有字的轮次不参与起名
    }
    if (!texts.length) return "";             // 起不出名字就什么都不写（不写空标题）
    const first = texts[0], last = texts[texts.length - 1];
    const ascii = !texts.some(autoCjk);
    const max = ascii ? 34 : AUTO_MAX;
    if (texts.length === 1 || last === first || last.indexOf(first) === 0 || first.indexOf(last) === 0) {
      return autoClip(first, max);
    }
    const a = autoClip(first, ascii ? 15 : 9);
    const b = autoClip(last, max - (ascii ? 15 : 9) - 3);   // a + " · " + b 不超预算
    return `${a} · ${b}`;
  }

  const AUTO_BAD = /^(?:新对话|对话|无标题|untitled|new chat|chat|yes|no|ok|okay)$/i;
  const AUTO_TITLE_SYS = "给这段对话起一个不超过12个字的中文标题。只输出标题，不要引号、不要标点、不要解释、不要思考过程。";

  function autoCleanTitle(raw) {
    let s = String(raw || "").replace(/[\s\S]*?<\/think>/gi, " ").replace(/<\/?think>/gi, " ");
    let line = "";
    for (const piece of s.split("\n")) {
      const p = piece.trim().replace(/^`+|`+$/g, "").trim();
      if (p) { line = p; break; }
    }
    line = line.replace(/^[-*#>\s]+/, "").trim();
    line = line.replace(/^(?:标题|题目)\s*[:：]\s*/, "");
    line = line.replace(/["“”‘’'。！？!?，,、.…]/g, "").trim();
    line = Array.from(line).slice(0, 16).join("");
    if (!line || AUTO_BAD.test(line)) return "";
    return line;
  }

  function autoTitleSnippet(msgs) {
    const bits = [];
    for (const m of msgs || []) {
      if (!m || (m.role !== "user" && m.role !== "assistant")) continue;
      const bit = String(m.text == null ? "" : m.text).slice(0, 2048).replace(/\s+/g, " ").trim();
      if (!bit) continue;
      bits.push((m.role === "user" ? "用户：" : "助手：") + bit.slice(0, 160));
    }
    return bits.slice(-6).join("\n");
  }

  function autoTitleModel(snippet, signal) {
    const body = {
      model: "strata",
      messages: [
        { role: "system", content: AUTO_TITLE_SYS },
        { role: "user", content: snippet },
      ],
      max_tokens: 24,
      temperature: 0.2,
      enable_thinking: false,
      chat_template_kwargs: { enable_thinking: false },
      stream: false,
    };
    return fetch("/v1/chat/completions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: signal,
    }).then((r) => {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }).then((d) => {
      const msg = d && d.choices && d.choices[0] && d.choices[0].message;
      return String((msg && (msg.content || msg.reasoning_content || "")) || "").trim();
    });
  }

  function autoAbortPending() {
    autoSeq++;
    if (autoNameTimer) { clearTimeout(autoNameTimer); autoNameTimer = null; }
    if (autoAbort) { try { autoAbort.abort(); } catch (e) { /* 已经结束 */ } autoAbort = null; }
  }

  async function autoName() {
    if (pageVar("listOn") !== true) return;                 // 侧栏会话列表关着：页面没有会话记录可写
    const msgs = pageVar("messages");
    const chat = pageVar("chat");
    const st = pageVar("chatStore");
    const H = pageVar("H") || pageVar("StrataHistory");
    const render = pageVar("renderSidebar");
    if (!Array.isArray(msgs) || !chat || !chat.id || !st || !H || typeof st.put !== "function") return;
    const last = msgs[msgs.length - 1];
    const sig = chat.id + "|" + msgs.length + "|" + (last && last.role) + "|" + String((last && last.text) || "").length;
    if (sig === autoLastSig) return;
    autoLastSig = sig;
    const mine = autoBook()[chat.id];
    if (mine === AUTO_MANUAL) return;                       // 亲手改过：永久不再自动改
    if (chat.title && chat.title !== mine) {                // 库里的名字不是我写的：导进来的、别处改的、或人亲手改的
      autoRemember(chat.id, AUTO_MANUAL);
      return;
    }
    const id = chat.id, prevTitle = chat.title || "";
    const snippet = autoTitleSnippet(msgs);
    if (!snippet) return;
    const seq = ++autoSeq;
    if (autoAbort) { try { autoAbort.abort(); } catch (e) { /* 已经结束 */ } }
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    autoAbort = ctrl;
    let title = "";
    try {
      const raw = await autoTitleModel(snippet, ctrl ? ctrl.signal : undefined);
      title = autoCleanTitle(raw);
    } catch (e) {
      if (e && (e.name === "AbortError" || /abort/i.test(String(e)))) return;
      title = autoTitle(msgs);                              // 模型起名失败：退回本地裁剪
    } finally {
      if (autoAbort === ctrl) autoAbort = null;
    }
    if (seq !== autoSeq) return;
    if (!title) title = autoTitle(msgs);
    if (!title) return;
    const cur = pageVar("chat");
    if (!cur || cur.id !== id || cur !== chat || pageVar("messages") !== msgs) return;
    const book = autoBook();
    if (book[id] === AUTO_MANUAL) return;
    if (cur.title && cur.title !== prevTitle) { autoRemember(id, AUTO_MANUAL); return; }
    if (cur.title === title) return;
    cur.title = title;
    autoRemember(id, title);
    try { st.put(H.cleanChat(cur)); } catch (e) { /* 库写不进去就算了，标题至少这次页面上是对的 */ }
    try { if (typeof render === "function") render(); } catch (e) { /* 重画失败不动页面 */ }
  }

  function autoNameSoon() {
    if (autoNameTimer) clearTimeout(autoNameTimer);
    autoNameTimer = setTimeout(() => {
      autoNameTimer = null;
      autoName().catch(() => {});
    }, 250);
  }

  // 接管页面的 setBusy()：每轮回答结束（setBusy(false)）后起一次标题；新消息开始生成时取消未完成的标题请求
  function watchAutoName() {
    const orig = pageVar("setBusy");
    if (typeof orig !== "function") return false;
    if (orig.__sxAutoBusy) return true;                     // 已经包过（或这轮注入跑了两次）
    let wasBusy = false;
    const wrapped = function (on) {
      if (on) { wasBusy = true; autoAbortPending(); }
      const r = orig.apply(this, arguments);
      try { if (!on && wasBusy) { wasBusy = false; autoNameSoon(); } } catch (e) { /* 改名失败不影响发消息 */ }
      return r;
    };
    wrapped.__sxAutoBusy = true;
    try { window.setBusy = wrapped; } catch (e) { return false; }
    return true;
  }

  // 会话名也可能是页面自己的重命名改的：包一层 renameChat，提交时直接记成「亲手改过」
  function watchManualRename() {
    const orig = pageVar("renameChat");
    if (typeof orig !== "function" || orig.__sxManual) return;
    const wrapped = function (row, c) {
      if (!c || !c.id) return orig.apply(this, arguments);
      const prev = c.title;
      const r = orig.apply(this, arguments);
      try {
        const input = row && row.querySelector ? row.querySelector(".chat-item__input") : null;
        if (input) {
          // 提交（Enter 或点外面）与放弃（Escape）都走 finish：标题变了就是人亲手改的
          const done = () => { if (c.title !== prev) autoRemember(c.id, AUTO_MANUAL); };
          input.addEventListener("keydown", done, { once: true });
          input.addEventListener("blur", done, { once: true });
        }
      } catch (e) { /* 记不上就靠 autoName 里的比对 */ }
      return r;
    };
    wrapped.__sxManual = true;
    try { window.renameChat = wrapped; } catch (e) { /* 包不上就靠 autoName 里的比对 */ }
  }

  function startAutoName() {
    if (autoTimer) return;
    try {                                     // 调试与下一轮复用：把起名逻辑暴露出去（只读，不写库）
      window.sxAutoTitle = autoTitle;
      window.sxAutoTidy = autoTidy;
      window.sxAutoCleanTitle = autoCleanTitle;
      window.sxAutoName = autoName;
    } catch (e) { /* 暴露不了不影响功能 */ }
    const ready = () => {
      const ok = watchAutoName();
      watchManualRename();
      if (ok) { clearInterval(autoTimer); autoTimer = null; }
    };
    ready();
    let tries = 0;
    autoTimer = setInterval(() => { ready(); if (++tries > 40) { clearInterval(autoTimer); autoTimer = null; } }, 500);
  }

  // ---------- 侧栏多选：置顶 / 下载 / 删除 ----------
  // 开关就是侧栏标题栏那颗 #sidebar-import（原来只干「导入会话」）。点一下进入多选，再点一下或 Esc 退出；
  // 导入没丢：长按 550ms 或 Shift+点击。多选时点行是勾选，行自己的打开/改名/删除都由捕获阶段拦住。
  const PIN_KEY = "sx.pinned";          // 置顶的会话号，最新的排最前；页面没有置顶这个概念，只能放这儿
  const sel = { on: false, ids: new Set() };
  let sideObs = null, dressing = false, pickTimer = null;

  function sidebarBox() { return document.getElementById("sidebar-list"); }
  function pageChats() { const v = pageVar("chats"); return Array.isArray(v) ? v : null; }
  function pageRender() { const f = pageVar("renderSidebar"); return typeof f === "function" ? f : null; }
  function pageToast(kind, key, vars) {
    const f = pageVar("toast");
    if (typeof f === "function") { try { f(kind, t(key, vars)); return true; } catch (e) { /* 页面没接住就算了 */ } }
    return false;
  }

  // ----- 置顶（localStorage，一次一个数组，顺序就是显示顺序）
  function pinnedList() {
    try {
      const v = JSON.parse(localStorage.getItem(PIN_KEY) || "[]");
      return Array.isArray(v) ? v.filter((x) => typeof x === "string") : [];
    } catch (e) { return []; }
  }
  function setPinned(list) {
    try { localStorage.setItem(PIN_KEY, JSON.stringify(list)); } catch (e) { /* 存不住就只在这次页面里算 */ }
  }
  function svgIcon(id, cls) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", cls || "st-icon");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "web/sprite.svg#" + id);
    svg.appendChild(use);
    return svg;
  }
  // #sidebar-import 的图标：内联 24×24 描边图形，颜色跟 currentColor；语义只在按钮的 aria-label 上
  const GLYPH_LIST = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
    'stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="5" width="6" height="6" rx="1.5"/>' +
    '<line x1="12" y1="8" x2="22" y2="8"/><rect x="2" y="13" width="6" height="6" rx="1.5"/>' +
    '<line x1="12" y1="16" x2="22" y2="16"/></svg>';
  const GLYPH_EXIT = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
    'stroke-linecap="round" stroke-linejoin="round"><line x1="6" y1="6" x2="18" y2="18"/>' +
    '<line x1="18" y1="6" x2="6" y2="18"/></svg>';
  // 换图标只换一次节点：svg 上记着当前是哪个，值没变就不碰 DOM（不再每次心跳重写 <use href>）
  function importGlyph(btn, key) {
    if (!btn) return;
    const cur = btn.querySelector(":scope > svg");
    if (cur && cur.dataset.sxGlyph === key) return;
    const tpl = document.createElement("template");
    tpl.innerHTML = key === "exit" ? GLYPH_EXIT : GLYPH_LIST;
    const svg = tpl.content.firstElementChild;
    svg.setAttribute("class", "st-icon");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    svg.dataset.sxGlyph = key;
    if (cur) cur.replaceWith(svg); else btn.insertBefore(svg, btn.firstChild);
  }
  function markPin(row) {
    if (row.querySelector(":scope > .sx-pinmark")) return;
    const m = document.createElement("span");
    m.className = "sx-pinmark";
    m.title = t("sel.pinned");
    m.appendChild(svgIcon("i-chevron"));
    row.insertBefore(m, row.firstChild);
  }
  // 当前顺序已经是「置顶组在前、其余照旧」就不动，避免和宿主重渲染互相触发
  function applyPins() {
    const box = sidebarBox();
    if (!box) return;
    const rows = new Map();
    box.querySelectorAll(".chat-item").forEach((r) => { if (r.dataset.id) rows.set(r.dataset.id, r); });
    let pins = pinnedList();
    const alive = pins.filter((id) => rows.has(id));
    // 删掉的、换了浏览器后没有的，顺手清掉；一行都还没画出来的时候不碰，别把标记当成脏数据洗了
    if (rows.size && alive.length !== pins.length) { setPinned(alive); pins = alive; }
    const want = rows.size ? alive : pins;
    let ok = want.length > 0;
    let el = box.firstElementChild;
    if (!ok || !el || !el.classList.contains("sx-pin-head")) ok = false;
    else {
      el = el.nextElementSibling;
      for (const id of want) {
        if (!el || el.dataset.id !== id) { ok = false; break; }
        el = el.nextElementSibling;
      }
    }
    if (ok) {                                                       // 顺序已经对了：只补标记
      rows.forEach((r, id) => {
        const m = r.querySelector(":scope > .sx-pinmark");
        if (want.indexOf(id) >= 0) markPin(r); else if (m) m.remove();
      });
      return;
    }
    box.querySelectorAll(":scope > .sx-pin-head").forEach((h) => h.remove());
    rows.forEach((r) => { const m = r.querySelector(":scope > .sx-pinmark"); if (m) m.remove(); });
    if (!want.length) return;
    const frag = document.createDocumentFragment();
    const head = document.createElement("p");
    head.className = "sidebar-group sx-pin-head";
    head.textContent = t("sel.pinned");
    frag.appendChild(head);
    for (const id of want) {
      const r = rows.get(id);
      if (!r) continue;
      markPin(r);
      frag.appendChild(r);                                         // 从原来的分组里搬出来
    }
    box.insertBefore(frag, box.firstChild);
    // 搬空了的分组标题没人跟着了，收掉
    box.querySelectorAll(":scope > .sidebar-group:not(.sx-pin-head)").forEach((g) => {
      let n = g.nextElementSibling;
      if (!n || n.classList.contains("sidebar-group") || n.classList.contains("sidebar-empty")) g.remove();
    });
  }

  // ----- 行的多选外形：右移、右侧一颗勾选圆
  function makePick() {
    const s = document.createElement("span");
    s.className = "sx-pick";
    s.setAttribute("aria-hidden", "true");
    s.appendChild(svgIcon("i-check"));
    return s;
  }
  function applyMultiRows() {
    const side = document.getElementById("sidebar");
    const box = sidebarBox();
    if (!side || !box) return;
    const list = pageChats();
    if (list) {
      const have = new Set(list.map((c) => (c ? c.id : "")));
      for (const id of [...sel.ids]) if (!have.has(id)) sel.ids.delete(id);   // 已经不在了的会话不再算选中
    }
    if (side.classList.contains("sx-multi") !== sel.on) side.classList.toggle("sx-multi", sel.on);
    box.querySelectorAll(".chat-item").forEach((r) => {
      const onRow = r.classList.contains("sx-on");
      if (sel.on) {
        if (!r.querySelector(":scope > .sx-pick")) r.appendChild(makePick());
        const want = sel.ids.has(r.dataset.id);
        if (onRow !== want) r.classList.toggle("sx-on", want);
      } else {
        r.querySelectorAll(":scope > .sx-pick").forEach((p) => p.remove());
        dropClass(r, "sx-on");
      }
    });
  }

  // ----- 底部操作条：三颗按钮，没选中就置灰
  function mkBarBtn(key, icon, cls) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "st-btn " + cls;
    b.appendChild(svgIcon(icon, "st-icon st-icon--sm"));
    const sp = document.createElement("span");
    sp.dataset.sx = key;
    sp.textContent = t(key);
    b.appendChild(sp);
    b.setAttribute("aria-label", t(key));
    return b;
  }
  function buildBar() {
    const side = document.getElementById("sidebar");
    if (!side) return null;
    let bar = document.getElementById("sx-selbar");
    if (!bar) {
      bar = document.createElement("div");
      bar.id = "sx-selbar";
      bar.dataset.on = "0";
      const count = document.createElement("span");
      count.className = "sx-selbar__count";
      const rowEl = document.createElement("div");
      rowEl.className = "sx-selbar__row";
      bar._count = count;
      bar._pin = mkBarBtn("sel.pin", "i-chevron", "st-btn--secondary");
      bar._save = mkBarBtn("sel.save", "i-download", "st-btn--secondary");
      bar._del = mkBarBtn("sel.del", "i-trash", "st-btn--danger");
      bar._pin.onclick = () => togglePin();
      bar._save.onclick = () => saveSelected();
      bar._del.onclick = () => removeSelected();
      rowEl.appendChild(bar._pin); rowEl.appendChild(bar._save); rowEl.appendChild(bar._del);
      bar.appendChild(count);
      bar.appendChild(rowEl);
    }
    const tabs = side.querySelector(".st-tabs");
    if (bar.parentElement !== side) side.insertBefore(bar, tabs || null);
    else if (tabs && bar.nextElementSibling !== tabs) side.insertBefore(bar, tabs);
    return bar;
  }
  function updateBar() {
    const bar = buildBar();
    if (!bar) return;
    setAttr(bar, "data-on", sel.on ? "1" : "0");
    const n = sel.ids.size;
    setText(bar._count, sel.on ? (n ? t("sel.count", { n: n }) : t("sel.none")) : "");
    const pins = pinnedList();
    const allPinned = n > 0 && [...sel.ids].every((id) => pins.indexOf(id) >= 0);
    const key = allPinned ? "sel.unpin" : "sel.pin";
    // 标签只挂在按钮里的 span 上：挂到按钮上会被 applyLang 的 textContent 把图标连同 span 一块冲掉
    for (const [btn, k] of [[bar._pin, key], [bar._save, "sel.save"], [bar._del, "sel.del"]]) {
      const label = t(k);
      const sp = btn.querySelector("span");
      if (sp) { setAttr(sp, "data-sx", k); setText(sp, label); }
      setAttr(btn, "aria-label", label);
      setAttr(btn, "title", label);
      setDisabled(btn, n === 0);
    }
  }

  // ----- 进出多选
  function enterSel() {
    if (sel.on) return;
    const side = document.getElementById("sidebar");
    if (side && side.dataset.open === "false") return;   // 窄轨里没有行可选，别进多选
    sel.on = true;
    sel.ids.clear();
    dressSidebar(false);
  }
  function exitSel() {
    if (!sel.on) return;
    sel.on = false;
    sel.ids.clear();
    dressSidebar(false);
  }

  // ----- 那颗按钮：单击开关多选；长按 / Shift+点击 仍然导入（页面原来的处理函数存进 importClick）
  let importClick = null, importHookTimer = null;
  function runImport() {
    if (sel.on) exitSel();
    if (typeof importClick === "function") { try { importClick(); return; } catch (e) { /* 落到下面 */ } }
    const f = document.getElementById("sidebar-import-file");
    if (f) f.click();
  }
  // 这颗键被插件接管后 id 改成了 sidebar-select（旧名 sidebar-import 只用于找到它）；
  // 页面原来的导入处理函数已经抓在 importClick 里，所以 Shift/长按导入照旧可用。
  function selButton() {
    return document.querySelector('[data-sx-role="multiselect"]') || document.getElementById("sidebar-import");
  }
  function syncImportBtn() {
    const btn = selButton();
    if (!btn) return;
    if (typeof btn.onclick === "function") { importClick = btn.onclick; btn.onclick = null; }   // 页面可能又挂回来了
    const key = sel.on ? "sel.exit" : "sel.enter";
    const label = t(key);
    setAttr(btn, "title", label);
    setAttr(btn, "aria-label", label);
    setAttr(btn, "aria-pressed", sel.on ? "true" : "false");
    importGlyph(btn, sel.on ? "exit" : "list");   // 内联图标，进出多选各换一次节点
  }
  function hookImportBtn() {
    const btn = document.getElementById("sidebar-import") || selButton();
    if (!btn || btn.dataset.sxSelBtn === "1") return;
    // 页面 start() 在非英文界面要先 await 拉语言包，回来后才跑 initChats() 给
    // #sidebar-import 挂导入 onclick。提前改名会让 initChats() 按旧 id 拿到 null 而中断，
    // 所以等页面挂好 onclick 再接管（还是会把它存进 importClick 并正名成 sidebar-select）。
    if (typeof btn.onclick !== "function") {
      if (!importHookTimer) {
        importHookTimer = setInterval(() => {
          const b = document.getElementById("sidebar-import");
          if (!b || typeof b.onclick !== "function") return;
          clearInterval(importHookTimer);
          importHookTimer = null;
          hookImportBtn();
        }, 20);
      }
      return;
    }
    btn.dataset.sxSelBtn = "1";
    // 这颗键现在管的是“多选”，不再是“导入”：把会把它重新标成 import 的 i18n 属性摘掉，
    // id 也正名成 sidebar-select（原先的 oncl 已抓进 importClick，Shift/长按导入仍然能用）。
    btn.removeAttribute("data-i18n-title");
    btn.removeAttribute("data-i18n-label");
    btn.dataset.sxRole = "multiselect";
    btn.id = "sidebar-select";
    if (typeof btn.onclick === "function") { importClick = btn.onclick; btn.onclick = null; }
    let hold = null, held = false;
    const stop = () => { if (hold) { clearTimeout(hold); hold = null; } };
    btn.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || e.shiftKey) return;
      held = false;
      stop();
      hold = setTimeout(() => { held = true; hold = null; runImport(); }, 550);
    });
    btn.addEventListener("pointerup", stop);
    btn.addEventListener("pointerleave", stop);
    btn.addEventListener("pointercancel", stop);
    btn.addEventListener("click", (e) => {
      if (held) { held = false; e.preventDefault(); return; }   // 长按已经当导入用掉了
      if (e.shiftKey) { runImport(); return; }                  // Shift+点击：仍然是导入
      if (sel.on) exitSel(); else enterSel();
    });
  }

  // ----- 一次把侧栏收拾干净：置顶在前、多选外形、底部条、那颗钮
  function dressSidebar(force) {
    const box = sidebarBox();
    if (!box || dressing) return;
    dressing = true;
    if (sideObs) sideObs.disconnect();
    try {
      if (force) { const h = box.querySelector(":scope > .sx-pin-head"); if (h) h.remove(); }
      applyPins();
      applyMultiRows();
      updateBar();
      hookImportBtn();
      syncImportBtn();
    } catch (e) { /* 侧栏还在画就等下一次 */ }
    dressing = false;
    if (sideObs) sideObs.observe(box, { childList: true });
  }

  // ----- 置顶（再点一次取消）
  function togglePin() {
    const ids = [...sel.ids];
    if (!ids.length) return;
    const pins = pinnedList();
    const next = ids.every((id) => pins.indexOf(id) >= 0)
      ? pins.filter((id) => ids.indexOf(id) < 0)            // 全已置顶：取消
      : ids.concat(pins.filter((id) => ids.indexOf(id) < 0)); // 否则置顶，新置顶排最前
    setPinned(next);
    // 页面重画一次，取消置顶的那行才能回到它原来的分组里（否则会停在置顶组的尾巴上）
    const render = pageRender();
    if (render) { try { render(); } catch (e) { /* 重画失败就只好按现成的顺序来 */ } }
    dressSidebar(true);
  }

  // ----- 下载：自己按页面导出模板拼 Markdown，直接落盘
  // 以前是临时换掉页面的 messages、再包一层 HTMLAnchorElement.prototype.click 改文件名，问题很大：
  // 任何一步抛错都会把被改写的原型方法留在页面上，而且把页面的全局状态改了一遍。现在只读会话数据。
  function stamp() {
    const d = new Date(), p = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}-${p(d.getHours())}-${p(d.getMinutes())}`;
  }
  function chatName(c, H) {
    let raw = "chat";
    try { raw = H && H.chatTitle ? H.chatTitle(c, "chat") : (c.title || "chat"); } catch (e) { raw = "chat"; }
    return String(raw).replace(/[\\/:*?"<>|\r\n\t]+/g, "-").replace(/\s+/g, " ").trim().slice(0, 40) || "chat";
  }
  // 与 app.js:1595-1604 的导出模板逐字一致（自己拼，不再借页面的导出函数）
  function mdFor(msgs) {
    const model = (pageVar("health") || {}).model || "Assistant";
    const tools = (m) => (m.tools || []).filter((x) => x.result != null).map((x) =>
      `<details><summary>Tool ${x.server ? `${x.server} / ` : ""}${x.tool || x.name}${x.ok ? "" : " (error)"}</summary>\n\n` +
      "```json\n" + JSON.stringify(x.arguments || {}, null, 2) + "\n```\n\n```\n" + x.result + "\n```\n\n</details>\n\n").join("");
    return msgs.map((m) => m.role === "user" ? `## You\n\n${m.text}\n` :
      `## ${model}\n\n` + (m.reasoning ? `<details><summary>Thinking</summary>\n\n${m.reasoning}\n\n</details>\n\n` : "") +
      tools(m) + (m.text || m.error || "") + "\n").join("\n");
  }
  function downloadMd(name, text) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/markdown" }));
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  }
  function saveSelected() {
    const ids = [...sel.ids];
    if (!ids.length) return;
    const list = pageChats() || [];
    const H = pageVar("H") || pageVar("StrataHistory");
    let saved = 0;
    for (const id of ids) {
      const c = list.find((x) => x && x.id === id);
      if (!c || !Array.isArray(c.messages) || !c.messages.length) continue;
      downloadMd(`strata-chat-${chatName(c, H)}-${stamp()}.md`, mdFor(c.messages));
      saved++;
    }
    if (saved) pageToast("info", "sel.saved", { n: saved });
  }

  // ----- 删除：先确认，再走页面自己的 deleteChat（它同时删库、切到下一场、给 Undo）；没有就直删库 + 重画
  function confirmBox(title, text) {
    return new Promise((resolve) => {
      const wrap = document.createElement("div");
      wrap.id = "sx-confirm";
      wrap.innerHTML = '<div class="sx-confirm__card" role="dialog" aria-modal="true">' +
        '<p class="sx-confirm__title"></p><p class="sx-confirm__text"></p>' +
        '<div class="sx-confirm__row"><button type="button" class="st-btn st-btn--secondary"></button>' +
        '<button type="button" class="st-btn st-btn--danger"></button></div></div>';
      wrap.querySelector(".sx-confirm__title").textContent = title;
      wrap.querySelector(".sx-confirm__text").textContent = text;
      const btns = wrap.querySelectorAll(".sx-confirm__row .st-btn");
      btns[0].textContent = t("sel.cancel");
      btns[1].textContent = t("sel.confirm");
      const done = (v) => {
        document.removeEventListener("keydown", onKey, true);
        wrap.remove();
        resolve(v);
      };
      const onKey = (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); done(false); } };
      btns[0].onclick = () => done(false);
      btns[1].onclick = () => done(true);
      wrap.addEventListener("click", (e) => { if (e.target === wrap) done(false); });
      document.addEventListener("keydown", onKey, true);
      document.body.appendChild(wrap);
      btns[1].focus();
    });
  }
  async function removeSelected() {
    const ids = [...sel.ids];
    if (!ids.length) return;
    const ok = await confirmBox(ids.length === 1 ? t("sel.confirmOne") : t("sel.confirmTitle", { n: ids.length }), t("sel.confirmText"));
    if (!ok) return;
    const list = pageChats() || [];
    const del = pageVar("deleteChat");
    const st = pageVar("chatStore");
    let gone = 0;
    for (const id of ids) {
      const c = list.find((x) => x && x.id === id);
      if (!c) continue;
      let viaPage = false;
      if (typeof del === "function") {
        try { del(c); viaPage = true; gone++; } catch (e) { viaPage = false; }
      }
      if (viaPage) continue;
      const i = list.indexOf(c);
      if (i >= 0) list.splice(i, 1);                                  // 兜底：页面那把数组 + 库里的记录
      try { if (st && typeof st.remove === "function") st.remove(id); } catch (e) { /* 库写不进去就算了 */ }
      gone++;
    }
    const render = pageRender();
    if (render) { try { render(); } catch (e) { /* 重画失败不动页面 */ } }
    for (const id of ids) if (!(pageChats() || []).some((c) => c && c.id === id)) sel.ids.delete(id);
    dressSidebar(true);
    if (gone) pageToast("info", "sel.deleted", { n: gone });
  }

  function startMulti() {
    hookImportBtn();
    const box = sidebarBox();
    if (box && box.dataset.sxSelWatch !== "1") {
      box.dataset.sxSelWatch = "1";
      // 多选时点行就是勾选：捕获阶段拦下，行自己的打开/改名/删除都不执行
      box.addEventListener("click", (e) => {
        if (!sel.on) return;
        const row = e.target && e.target.closest ? e.target.closest(".chat-item") : null;
        if (!row || !row.dataset.id) return;
        e.preventDefault();
        e.stopPropagation();
        if (sel.ids.has(row.dataset.id)) sel.ids.delete(row.dataset.id); else sel.ids.add(row.dataset.id);
        applyMultiRows();
        updateBar();
      }, true);
      sideObs = new MutationObserver(() => dressSidebar(false));   // 页面自己重画侧栏后把置顶与勾选圆贴回去
      sideObs.observe(box, { childList: true });
    }
    document.addEventListener("keydown", (e) => {
      if (!sel.on || e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      exitSel();
    }, true);
    const side = document.getElementById("sidebar");
    if (side && side.dataset.sxSelHide !== "1") {
      side.dataset.sxSelHide = "1";
      new MutationObserver(() => { if (side.hidden && sel.on) exitSel(); })
        .observe(side, { attributes: true, attributeFilter: ["hidden"] });
    }
    // 换语言：置顶组标题与三颗按钮的文字跟着换
    if (document.documentElement.dataset.sxSelLang !== "1") {
      document.documentElement.dataset.sxSelLang = "1";
      new MutationObserver(() => dressSidebar(true))
        .observe(document.documentElement, { attributes: true, attributeFilter: ["lang"] });
    }
    dressSidebar(false);
    try { window.sxSelect = { enter: enterSel, exit: exitSel, dress: () => dressSidebar(true),
      state: () => ({ on: sel.on, ids: [...sel.ids], pinned: pinnedList() }) }; } catch (e) { /* 只是调试用 */ }
  }


  // 空状态（Ask anything）由转发层在首帧先藏起来（页面要等 IndexedDB 读完才知道有没有消息，
  // 中间那一帧会先画出 hero，刷新已有会话时就是一次闪）。这里只在“确实是空会话、且静了 500ms”
  // 之后才让它显现，所以有会话的刷新全程看不到它。
  function watchEmptyHero() {
    const el = document.getElementById("chat-empty");
    if (!el) return;
    let t = null;
    const decide = () => {
      if (el.hidden) { clearTimeout(t); t = null; el.style.visibility = "hidden"; return; }
      if (t) return;
      t = setTimeout(() => { t = null; if (!el.hidden) el.style.visibility = "visible"; }, 500);
    };
    new MutationObserver(decide).observe(el, { attributes: true, attributeFilter: ["hidden"] });
    const chat = document.getElementById("chat");
    if (chat) new MutationObserver(decide).observe(chat, { childList: true });
    decide();
  }


  // 会话区在首帧被转发层遮住（避免刷新时把“空状态/旧布局”闪一下）。这里等页面把消息画出来
  // （或者静了 220ms）再淡入，期间用户看到的是纯底色，不会有文字突变。
  function revealChat() {
    const chat = document.getElementById("chat");
    if (!chat) return;
    let done = false, t = null;
    const go = () => {
      if (done) return;
      done = true;
      chat.style.transition = "opacity 400ms ease-out";
      chat.style.visibility = "visible";
      requestAnimationFrame(() => { chat.style.opacity = "1"; });
      setTimeout(() => { chat.style.transition = ""; }, 460);
    };
    const arm = () => { if (done) return; clearTimeout(t); t = setTimeout(go, 220); };
    new MutationObserver(arm).observe(chat, { childList: true, subtree: true });
    setTimeout(go, 400);                 // 兜底：再慢也不遮超过 400ms
  }

  function start() {
    document.documentElement.classList.add("sx-boot");   // 首帧关掉输入框过渡，见 css 里的 html.sx-boot
    injectStyle();
    cotLoad();                                           // 设置抽屉挂载时要用已存的翻译开关与选项
    bootAppearance();
    installSidebarSlide();
    watchDrawer();
    hydrateOnce().then(mirrorOnce).catch(() => { mirrorOnce(); });
    watchActions();
    startEmoji();
    startCot();
    watchEmptyHero();
    revealChat();
    watchComposer();
    watchPaste();
    clickToFocus();
    mountJump();
    sxLoadSprite();
    moveModelButton();
    moveBrand();
    try {                                   // 调试截图用：带 sxside 展开侧栏，带 sxdrawer 展开设置抽屉
      const q = new URLSearchParams(location.search);
      if (q.has("sxside")) {
        const side = document.getElementById("sidebar");
        if (side) side.hidden = false;
      }
      if (q.has("sxdrawer")) {
        const dr = document.getElementById("drawer");
        if (dr) { dr.dataset.open = "true"; dr.setAttribute("aria-hidden", "false"); }
      }
    } catch (e) {}
    placeTabs();
    const sideBox = document.getElementById("sidebar");
    if (sideBox) new MutationObserver(() => {
      placeTabs();
      if (sideBox.dataset.open === "false" && sel.on) exitSel();   // 收成窄轨就退出多选
    }).observe(sideBox, { attributes: true, attributeFilter: ["hidden", "data-open"] });   // 窄屏开关覆盖层时页签也要跟着换地方
    const chatBox = document.getElementById("view-chat");
    if (chatBox) new MutationObserver(placeTabs).observe(chatBox, { attributes: true, attributeFilter: ["hidden"] });
    const drawerBox = document.getElementById("drawer");
    if (drawerBox) new MutationObserver(() => placeToggle()).observe(drawerBox,
      { attributes: true, attributeFilter: ["data-open"] });
    addEventListener("resize", placeTabs);            // 跨过 760 时按钮与页签都要换个地方
    // 一条 2 秒的心跳：模型按钮、页签、侧栏收拾、来源卡都排进同一帧，一帧里只跑一遍；页面在后台时整帧跳过
    let tickQueued = false;
    const tick = () => {
      if (tickQueued) return;
      tickQueued = true;
      requestAnimationFrame(() => {
        tickQueued = false;
        if (document.hidden) return;
        moveModelButton();
        placeTabs();
        dressSidebar(false);
        tickSources();
      });
    };
    setInterval(tick, 2000);
    tick();
    applyLang();
    watchLang();
    setInterval(mirrorOnce, MIRROR_MS);
    document.addEventListener("visibilitychange", () => { if (document.hidden) mirrorOnce(); else { pollAsk(); tick(); } });
    window.addEventListener("pagehide", () => { mirrorOnce(true); });
    hideExport();
    trimExpertsLabel();
    startAutoName();
    startMulti();
    wrapFetch();
    pollAsk();
    setInterval(pollAsk, POLL_MS);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) pollAsk(); });
    // 两帧后再恢复过渡：一帧给样式落位，一帧给真正画出来
    requestAnimationFrame(() => requestAnimationFrame(() =>
      document.documentElement.classList.remove("sx-boot")));
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
