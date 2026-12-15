'use strict';
const $ = (id) => document.getElementById(id);
const { items, groups, categories, patches, labels, resources, cached, current, build, pathBuild } =
  window.archive;
const fmt = (number) => number.toLocaleString('en-US', { maximumFractionDigits: 10 });
const escapeText = (value) =>
  String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
const day = (index) => (index < 0 ? '时间未知' : patches[index][0].slice(0, 10));
const version = (index) => (index < 0 ? patches[0][1] : patches[index][2]);
const latest = patches.length - 1;
const partSize = 500;
const gaps = patches.flatMap((patch, index) => (index && patch[1] !== version(index - 1) ? [index] : []));
const fields = {
  mass: '质量 (kg)',
  volume: '体积 (m³)',
  capacity: '容量 (m³)',
  packagedVolume: '包装体积 (m³)',
  radius: '半径 (m)',
  portionSize: '每份数量',
  basePrice: '基础价格 (ISK)',
  techLevel: '科技等级',
  metaLevel: '衍生等级',
  graphicID: '图形 ID',
  iconID: '图标 ID',
  marketGroupID: '市场组 ID',
  published: '公开发行',
  groupID: '组 ID',
};
const translations = new Map();
for (const [zh, en, key] of Object.values(labels)) {
  if (zh && en) translations.set(en, zh);
  if (zh && key) translations.set(key, zh);
}
items.sort((left, right) => left[0] - right[0]);
const dictionary = new Map(items.map((item) => [item[0], item]));
const search = new Map(items.map(([id, zh, en]) => [id, (id + ' ' + zh + ' ' + en).toLowerCase()]));
const origin = 'https://www.hoboleaks.space/';
const remote = 'https://resources.eveonline.com/';
const hashKey = /^[a-f0-9]{2}\/[a-f0-9]{16}_[a-f0-9]{32}$/;
const itemName = (item) => escapeText(item[1] || item[2] || 'Type ' + item[0]);
const thumb = (item) =>
  item[5]
    ? `<img loading="lazy" alt="" src="icons/${encodeURIComponent(item[5])}">`
    : '<span class="missing">◇</span>';
let selected,
  detail,
  events,
  a,
  b,
  activeTab = 'info',
  historyKind = 'all',
  comparisonKind = 'all';
const manual = new Set();
let results = [],
  rows = [],
  tree = [],
  expanded = manual,
  exactMatch,
  firstRow = -1,
  lastRow = -1,
  requestID = 0;
const directory = $('list');
const mobile = matchMedia('(max-width: 760px)');
const categoriesByID = new Map();
const byGroup = new Map();
for (const item of items) {
  const [, , , category, group] = item;
  if (!categoriesByID.has(category))
    categoriesByID.set(category, {
      key: 'c' + category,
      name: categories[category],
      icon: item,
      groups: [],
    });
  if (!byGroup.has(group)) {
    const branch = { key: 'g' + group, name: groups[group], icon: item, items: [] };
    byGroup.set(group, branch);
    categoriesByID.get(category).groups.push(branch);
  }
  byGroup.get(group).items.push(item);
}
const compareNames = new Intl.Collator('zh-CN', { numeric: true }).compare;
const catalog = [...categoriesByID.values()].sort((left, right) => compareNames(left.name, right.name));
for (const category of catalog) category.groups.sort((left, right) => compareNames(left.name, right.name));
window.parts = {};
const loading = new Map();

function loadPart(id) {
  const part = Math.floor(id / partSize);
  if (!loading.has(part)) {
    loading.set(
      part,
      new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = 'data/' + part + '.js';
        script.onload = () => resolve(window.parts[part]);
        script.onerror = () => {
          loading.delete(part);
          reject(new Error('物品文件加载失败，请检查 data 目录。'));
        };
        document.head.appendChild(script);
      }),
    );
  }
  return loading.get(part).then((rows) => rows[id]);
}

function filter(locate = false) {
  const term = $('query').value.trim().toLowerCase();
  const mode = $('filter').value;
  results = [];
  tree = [];
  exactMatch = undefined;
  expanded = term || mode ? new Set() : manual;
  for (const category of catalog) {
    const branches = [];
    const before = results.length;
    for (const group of category.groups) {
      const matchBranch =
        category.name.toLowerCase().includes(term) || group.name.toLowerCase().includes(term);
      const matches = group.items.filter(
        (item) =>
          (matchBranch || search.get(item[0]).includes(term)) &&
          (!mode ||
            (mode === 'history' && item[6]) ||
            (mode === 'icons' && item[7]) ||
            (mode === 'gone' && item[3] === -1)),
      );
      if (!matches.length) continue;
      results.push(...matches);
      if (term) {
        expanded.add(category.key);
        expanded.add(group.key);
        exactMatch ??= matches.find(
          ([id, zh, en]) => String(id) === term || zh.toLowerCase() === term || en.toLowerCase() === term,
        );
      }
      branches.push({ ...group, items: matches, count: matches.length });
    }
    if (branches.length) tree.push({ ...category, groups: branches, count: results.length - before });
  }
  $('count').textContent = fmt(results.length) + ' 件';
  directory.scrollTop = 0;
  if (locate && results.includes(selected)) locateSelected();
  else if (exactMatch) flatten(exactMatch);
  else if (tree.length === 1 && mode) {
    expanded.add(tree[0].key);
    if (tree[0].groups.length === 1) expanded.add(tree[0].groups[0].key);
    flatten();
  } else flatten();
}

function locateSelected() {
  expanded.add('c' + selected[3]);
  expanded.add('g' + selected[4]);
  flatten(selected);
}

function flatten(target) {
  rows = [];
  for (const category of tree) {
    category.start = rows.length;
    rows.push(category);
    if (expanded.has(category.key)) {
      for (const group of category.groups) {
        group.start = rows.length;
        rows.push(group);
        if (expanded.has(group.key)) rows.push(...group.items);
        group.end = rows.length;
      }
    }
    category.end = rows.length;
  }
  list(true, target ? rows.indexOf(target) : -1);
}

function itemRow(item) {
  return `<button data-id="${item[0]}" title="${itemName(item)} · ${escapeText(item[2])}" class="item ${item === selected ? 'chosen' : ''}">
    ${thumb(item)}<span><b>${itemName(item)}</b><small>${escapeText(item[1] ? item[2] : groups[item[4]])}</small></span><code>${item[0]}</code>
    </button>`;
}

function renderBranch(branch, offset, first, last, height) {
  const { key, start, end, count, icon, name } = branch;
  if (end <= first || start >= last) return '';
  const open = expanded.has(key);
  const category = !!branch.groups;
  const contains = category ? selected[3] === icon[3] : selected[4] === icon[4];
  let children = '';
  if (open && category) {
    children = branch.groups.map((group) => renderBranch(group, start, first, last, height)).join('');
  } else if (open) {
    const begin = Math.max(start + 1, first);
    children = `<div class="leaves" style="top:${(begin - start) * height}px">${rows.slice(begin, Math.min(last, end)).map(itemRow).join('')}</div>`;
  }
  return `<section class="branch ${category ? 'category' : 'group'}" style="top:${(start - offset) * height}px;height:${(end - start) * height}px">
    <button class="branchTitle ${contains ? 'current' : ''}" data-key="${key}" aria-expanded="${open}" title="${escapeText(name)}">
    <svg viewBox="0 0 12 12"><path d="M4 2l4 4-4 4"/></svg>${thumb(icon)}<b>${escapeText(name)}</b><code>${fmt(count)}</code>
    </button>${children}</section>`;
}

function list(force = false, focus = -1) {
  const height = parseInt(getComputedStyle(directory).getPropertyValue('--row'));
  if (force) $('results').style.height = rows.length * height + 'px';
  if (focus >= 0)
    directory.scrollTop =
      Math.max(0, focus - Math.max(2, Math.floor(directory.clientHeight / height / 3))) * height;
  const top = Math.floor(directory.scrollTop / height);
  const bottom = Math.ceil((directory.scrollTop + directory.clientHeight) / height);
  if (!force && firstRow <= top && lastRow >= Math.min(bottom, rows.length)) return;
  firstRow = Math.max(0, top - 8);
  lastRow = Math.min(rows.length, bottom + 8);
  $('results').innerHTML = rows.length
    ? tree.map((category) => renderBranch(category, 0, firstRow, lastRow, height)).join('')
    : '<p class="empty">未找到匹配物品</p>';
}

function toggleBranch(button) {
  const key = button.dataset.key;
  const index = rows.findIndex((row) => row.key === key);
  const height = button.offsetHeight;
  const stickyOffset = key.startsWith('g') ? height : 0;
  const wasOpen = expanded.delete(key);
  if (!wasOpen) expanded.add(key);
  const top = index * height;
  if (
    top < directory.scrollTop + stickyOffset ||
    (!wasOpen && top + height * 3 > directory.scrollTop + directory.clientHeight)
  ) {
    directory.scrollTop = top - stickyOffset;
  }
  flatten();
  $('results')
    .querySelector('[data-key="' + key + '"]')
    ?.focus({ preventScroll: true });
}

function choose(id) {
  const comparePair = activeTab === 'compare' && a != null && b != null;
  openItem(id, activeTab, comparePair ? a : undefined, comparePair ? b : undefined);
}

function makeEvents(data) {
  const observations = data[4].flatMap(([id, positions]) => {
    const [path, all] = resources[id];
    const entries = positions ? positions.map((pos) => all[pos]) : all;
    const kind = path.endsWith('_64.png') ? '图标文件' : path.endsWith('.gr2') ? '模型' : '贴图';
    return entries.map(([index, old, next, cid]) => [index, kind, path, old, next, cid]);
  });
  return data[3].concat(observations).sort((left, right) => left[0] - right[0]);
}

async function openItem(id, tab = 'info', from, to) {
  const item = dictionary.get(id);
  if (!item) return;
  const request = ++requestID;
  activeTab = tab;
  selected = item;
  for (const button of directory.querySelectorAll('.item'))
    button.classList.toggle('chosen', Number(button.dataset.id) === id);
  for (const button of directory.querySelectorAll('.branchTitle'))
    button.classList.toggle(
      'current',
      button.dataset.key === 'c' + item[3] || button.dataset.key === 'g' + item[4],
    );
  $('layout').classList.add('detail');
  $('hero').innerHTML =
    `<button class="back" id="back">‹ 目录</button><div class="portrait">${thumb(item)}</div>
    <div class="title"><div class="crumb">${escapeText(categories[item[3]])} <i>›</i> ${escapeText(groups[item[4]])} <code>Type ID ${id}</code></div>
    <h2>${itemName(item)} <span>${escapeText(item[1] ? item[2] : '')}</span></h2></div>`;
  $('back').onclick = () => {
    $('layout').classList.remove('detail');
    locateSelected();
  };
  $('versions').textContent = '';
  $('content').textContent = '加载物品资料…';
  detail = null;
  try {
    const data = await loadPart(id);
    if (request !== requestID) return;
    detail = data;
    events = makeEvents(data);
    const recent =
      events.findLast(
        (event) => event[1] === '图标文件' && event[3] && data[3].some((row) => row[0] === event[0]),
      ) ||
      data[3].at(-1) ||
      events.at(-1);
    b = to ?? recent?.[0] ?? latest;
    a = from ?? (recent ? b - 1 : 0);
    $('versions').textContent = new Set(events.map((entry) => entry[0])).size;
    if ($('filter').value === 'icons') historyKind = 'icon';
    show(tab);
  } catch (error) {
    if (request === requestID) $('content').textContent = error.message;
  }
}

function show(tab, reset = true) {
  if (!detail) return;
  activeTab = tab;
  document
    .querySelectorAll('nav button')
    .forEach((button) => button.classList.toggle('active', button.dataset.tab === tab));
  if (reset) $('content').scrollTop = 0;
  if (tab === 'info') info();
  if (tab === 'history') historyView();
  if (tab === 'compare') compare();
  const url = '#' + selected[0] + '/' + tab + (tab === 'compare' ? '/' + a + '/' + b : '');
  if (!location.hash) history.replaceState(null, '', url);
  else if (location.hash !== url) history.pushState(null, '', url);
}

function info() {
  const [description, properties, attributes, direct] = detail;
  const last = direct.at(-1);
  const values = Object.entries(properties)
    .map(
      ([key, value]) =>
        `<div><dt>${fields[key]}</dt><dd>${typeof value === 'boolean' ? (value ? '是' : '否') : key.endsWith('ID') ? value : fmt(value)}</dd></div>`,
    )
    .join('');
  $('content').innerHTML =
    `<div class="overview"><section><div class="sectionHead"><h3>物品描述</h3><code>${selected[3] === -1 ? '仅历史收录' : ''}</code></div>
    <div class="desc">${escapeText(description) || (selected[3] === -1 ? '当前静态数据未收录此物品，可查看历史变更。' : '当前静态数据未提供描述。')}</div>
    ${last ? `<button class="recent" data-patch="${last[0]}">最近直接变更　${day(last[0])} · ${version(last[0])} <span>对比 →</span></button>` : ''}
    </section>${values ? `<section><div class="sectionHead"><h3>基础信息</h3></div><dl>${values}</dl></section>` : ''}</div>
    ${
      attributes.length
        ? `<div class="sectionHead statsHead"><h3>Dogma 属性 <small>${attributes.length}</small></h3><input type="search" id="attribute" placeholder="查找属性或 ID"></div>
    <div class="stat headings"><span>属性名称</span><span>ID</span><span title="未换算百分比或时间单位">原始数值</span></div>
    <div id="dogma"></div>`
        : ''
    }`;
  if (!attributes.length) return;
  const update = () => {
    const term = $('attribute').value.toLowerCase();
    $('dogma').innerHTML =
      attributes
        .filter(([id]) => (id + ' ' + labels[id].join(' ')).toLowerCase().includes(term))
        .map(([id, value]) => {
          const [zh, en] = labels[id];
          return `<div class="stat"><span>${escapeText(zh || en)} <small>${escapeText(zh ? en : '')}</small></span><code>${id}</code><b>${fmt(value)}</b></div>`;
        })
        .join('') || '<p>没有匹配的属性</p>';
  };
  $('attribute').oninput = update;
  update();
}

function source(index, cid = '', text = '↗') {
  const url = origin + patches[index][3] + '.html' + (/^cid-\d+$/.test(cid) ? '#' + cid : '');
  return `<a class="source" href="${url}" title="打开 Hoboleaks 原文 · ${day(index)}" rel="noopener" target="_blank">${text}</a>`;
}
function isIcon(kind) {
  return kind === '图标' || kind === '图标文件';
}
function isFile(kind) {
  return ['模型', '贴图', '图标文件'].includes(kind);
}
function valueCell(value, kind, field) {
  if (value === '') return '<span class="muted">未记录</span>';
  if (hashKey.test(value)) {
    const md5 = value.split('_')[1];
    const image = cached.includes(value) ? 'icons/' + md5 + '.png' : remote + value;
    const icon = isIcon(kind)
      ? `<div class="historic"><img alt="历史图标" loading="lazy" src="${image}"><small hidden>原图不可用</small></div>`
      : '';
    return (
      icon +
      `<a class="hash" href="${remote + value}" target="_blank" rel="noopener" title="${value}">${md5.slice(0, 9)}…${md5.slice(-6)} ↗</a>`
    );
  }
  const text = escapeText(
    /^-?\d+(\.\d+)?$/.test(value) && !/id$/i.test(field) && Number.isSafeInteger(Number(value))
      ? fmt(Number(value))
      : value,
  );
  if (text.length > 350)
    return `<details><summary>${field === '描述' ? '展开描述' : '展开全文'}</summary>${text}</details>`;
  return text;
}

function row([index, kind, field, old, next, cid, warning]) {
  const file = isFile(kind);
  const title = file ? field.split('/').at(-1) : fields[field] || translations.get(field) || field;
  const delta = Number(next) - Number(old);
  const numeric =
    kind === '属性' &&
    !/id$/i.test(field) &&
    old &&
    next &&
    Number.isFinite(delta) &&
    Math.abs(delta) >= 1e-10;
  const change = numeric
    ? `<span class="delta ${delta < 0 ? 'down' : 'up'}">${delta > 0 ? '+' : ''}${fmt(delta)}</span>`
    : '';
  return `<div class="diffRow">
    <div class="field">${source(index, cid)}<b title="${escapeText(field)}">${escapeText(title)}</b>
    <small>${kind}${file ? ' · 路径关联' : title !== field ? ' · ' + escapeText(field) : ''}</small>
    ${warning ? '<small class="warning">中间记录不连续</small>' : ''}</div>
    <div class="val">${valueCell(old, kind, field)}</div><div class="val new">${valueCell(next, kind, field)}${change}</div></div>`;
}
const association =
  '<p class="muted note">文件按 Build ' +
  pathBuild +
  ' 的默认外观路径关联，旧版实际引用可能不同。哈希为归档记录的 MD5。</p>';
function historyView() {
  const modes = { all: '全部记录', direct: '直接变更', icon: '图标', asset: '模型与贴图' };
  const grouped = new Map();
  for (const entry of events) {
    const [index, kind] = entry;
    if (
      (historyKind === 'direct' && isFile(kind)) ||
      (historyKind === 'icon' && !isIcon(kind)) ||
      (historyKind === 'asset' && !['模型', '贴图'].includes(kind))
    )
      continue;
    if (!grouped.has(index)) grouped.set(index, []);
    grouped.get(index).push(entry);
  }
  const blocks = [...grouped]
    .reverse()
    .map(([index, entries], position) => {
      const counts = new Map();
      for (const [, kind] of entries) counts.set(kind, (counts.get(kind) || 0) + 1);
      const tags = [...counts].map(([key, count]) => key + ' ' + count).join('　');
      return `<details class="record" data-index="${index}" ${position === 0 ? 'open' : ''}><summary>
      <time>${day(index)}</time><b>Build ${version(index)}</b><span>${tags}</span></summary>
      <div class="origin">${patches[index][1]} → ${version(index)}　${patches[index][0].slice(11)} UTC　${source(index, '', '原文 ↗')}
      <div><button data-start="${index}">与最新版本对比</button><button data-patch="${index}">与前版对比 →</button></div></div>
      <div class="diffRow headings"><span>变更项</span><span>变更前</span><span>变更后</span></div>
      ${entries.map(row).join('')}</details>`;
    })
    .join('');
  $('content').innerHTML =
    `<div class="sectionHead"><h3>${grouped.size} 个版本</h3><select id="kind">${Object.entries(modes)
      .map(
        ([key, value]) => `<option value="${key}" ${key === historyKind ? 'selected' : ''}>${value}</option>`,
      )
      .join('')}</select></div>
    ${blocks || '<p class="empty">Hoboleaks 未收录此范围的变更。</p>'}${historyKind === 'direct' ? '' : association}`;
  $('kind').onchange = (event) => {
    historyKind = event.target.value;
    historyView();
  };
}

function netChanges(start, end, rows) {
  const result = new Map();
  for (const entry of rows) {
    const [index, kind, field, old, next, cid] = entry;
    if (index <= Math.min(start, end) || index > Math.max(start, end)) continue;
    const key = kind + '\t' + field;
    const existing = result.get(key);
    if (!existing) result.set(key, [...entry, false]);
    else {
      if (existing[4] !== old) existing[6] = true;
      existing[4] = next;
      existing[0] = index;
      existing[5] = cid;
    }
  }
  const rank = (kind) =>
    isIcon(kind) ? 0 : kind === '属性' ? 1 : kind === '模型' ? 2 : kind === '贴图' ? 4 : 3;
  const output = [...result.values()].sort((left, right) => rank(left[1]) - rank(right[1]));
  if (start > end) for (const entry of output) [entry[3], entry[4]] = [entry[4], entry[3]];
  return output;
}

const allVersions = Array.from({ length: latest + 2 }, (_, offset) => latest - offset);
let picking;
function renderChoices() {
  const term = $('versionQuery')
    .value.trim()
    .toLowerCase()
    .replace(/^build\s*/, '')
    .replaceAll('/', '-');
  const related = new Set([a, b, latest, ...events.flatMap(([index]) => [index, index - 1])]);
  const options = allVersions.filter(
    (index) =>
      (!$('related').checked || related.has(index)) &&
      (!term || String(version(index)).includes(term) || day(index).includes(term)),
  );
  $('choices').innerHTML =
    options
      .map(
        (index) =>
          `<button data-version="${index}" class="${index === (picking === 'a' ? a : b) ? 'picked' : ''}">
       <b>${version(index)}</b><span>${day(index)} ${index < 0 ? '' : patches[index][0].slice(11, 16)}</span>
       <small>${index === a ? 'A' : ''}${index === b ? 'B' : ''}</small></button>`,
      )
      .join('') || '<p class="empty">没有匹配的版本</p>';
  const chosen = $('choices').querySelector('.picked');
  $('choices').scrollTop = term || !chosen ? 0 : chosen.offsetTop - $('choices').clientHeight / 2;
}
function pickVersion(side) {
  picking = side;
  $('pickTitle').textContent = '选择版本 ' + side.toUpperCase();
  $('versionQuery').value = '';
  $('versionsDialog').showModal();
  renderChoices();
  $('versionQuery').focus();
}
$('related').onchange = $('versionQuery').oninput = renderChoices;
$('versionQuery').onkeydown = (event) => {
  if (event.key === 'Enter' && !event.isComposing) {
    event.preventDefault();
    $('choices').querySelector('button')?.click();
  }
};
$('choices').onclick = (event) => {
  const button = event.target.closest('button');
  if (!button) return;
  if (picking === 'a') a = Number(button.dataset.version);
  else b = Number(button.dataset.version);
  $('versionsDialog').close();
  comparisonKind = 'all';
  show('compare');
};
function selector(side, index) {
  const stamp = index < 0 ? '时间未知' : patches[index][0].slice(0, 16).replace('T', ' ');
  return `<button class="selector" id="${side}" aria-haspopup="dialog" title="选择版本 ${side.toUpperCase()} · UTC">
    <span>${side.toUpperCase()}</span><b>${version(index)}</b><time>${stamp}</time>
    <svg viewBox="0 0 16 16"><path d="m3 6 5 5 5-5"/></svg></button>`;
}

function compare() {
  const rows = netChanges(a, b, events);
  const restored = rows.filter((entry) => entry[3] === entry[4] && !entry[6]);
  const net = rows.filter((entry) => entry[3] !== entry[4] || entry[6]);
  const tabs = {
    all: ['全部', net],
    direct: ['直接变更', net.filter((entry) => !isFile(entry[1]))],
    icons: ['图标', net.filter((entry) => isIcon(entry[1]))],
    files: ['模型与贴图', net.filter((entry) => ['模型', '贴图'].includes(entry[1]))],
  };
  if (!tabs[comparisonKind][1].length) comparisonKind = 'all';
  const visible = tabs[comparisonKind][1];
  const days = Math.abs(Date.parse(day(a)) - Date.parse(day(b))) / 86400000;
  const gap = gaps.find((index) => index > Math.min(a, b) && index <= Math.max(a, b));
  const filters = Object.entries(tabs)
    .map(
      ([key, [label, values]]) =>
        `<button data-kind="${key}" aria-pressed="${comparisonKind === key}" ${values.length ? '' : 'disabled'}>${label} <span>${values.length}</span></button>`,
    )
    .join('');
  const last = events.at(-1)?.[0];
  $('content').innerHTML = `<div class="compareTools">
    <div class="picker">${selector('a', a)}<button id="swap" title="交换版本" aria-label="交换版本"><svg viewBox="0 0 20 20"><path d="M2 6h15l-4-4M18 14H3l4 4"/></svg></button>${selector('b', b)}
    <div class="range">${Number.isFinite(days) ? '相隔 <b>' + fmt(days) + '</b> 天' : ''}<small>UTC</small></div></div>
    <div class="chips">${filters}${last != null ? `<button class="jump" data-patch="${last}" title="${day(last)} · Build ${version(last)}">最近变更 →</button>` : ''}</div>
    ${gap === undefined ? '' : `<p class="warning">归档从 ${version(gap - 1)} 到 ${patches[gap][1]} 缺少衔接记录，仅汇总已知变更。</p>`}
    </div>
    ${
      a === b
        ? '<p class="empty">两侧为同一版本，请选择另一个版本。</p>'
        : visible.length
          ? `<div class="diffRow headings"><span>变更项</span><span>A　Build ${version(a)}</span><span>B　Build ${version(b)}</span></div>
      ${visible.map(row).join('')}`
          : '<p class="empty">所选区间未发现可确认的净变化。归档可能不完整。</p>'
    }
    ${restored.length && comparisonKind === 'all' ? `<details class="record"><summary>已恢复原值的字段（${restored.length}）</summary>${restored.map(row).join('')}</details>` : ''}
    ${visible.some((entry) => isFile(entry[1])) ? association : ''}
    <p class="muted note">按区间内首次旧值和末次新值汇总。点击 ↗ 查看末次记录。未出现的字段不代表已确认相同。</p>`;
  $('a').onclick = () => pickVersion('a');
  $('b').onclick = () => pickVersion('b');
  $('swap').onclick = () => {
    [a, b] = [b, a];
    show('compare');
  };
}

$('coverage').textContent = 'Hoboleaks　' + day(0) + ' — ' + day(latest);
$('about').onclick = () => $('help').showModal();
$('scope').textContent =
  fmt(patches.length) +
  ' 组补丁对比　·　' +
  fmt(current) +
  ' 个当前物品　·　' +
  fmt(items.length - current) +
  ' 个仅历史物品　·　当前 Build ' +
  build +
  '　·　外观路径 Build ' +
  pathBuild;
$('currentBuild').textContent = 'Build ' + build;
function resetDirectory() {
  $('query').value = $('filter').value = '';
  manual.clear();
  filter(true);
}
$('reset').onclick = resetDirectory;
$('collapse').onclick = () => {
  expanded.clear();
  directory.scrollTop = 0;
  flatten();
};
$('filter').onchange = () => {
  historyKind = $('filter').value === 'icons' ? 'icon' : 'all';
  filter();
};
$('query').oninput = () => filter(!$('query').value && !$('filter').value);
directory.onscroll = () => list();
new ResizeObserver(() => list(true)).observe(directory);
document.addEventListener('keydown', (event) => {
  if (
    event.isComposing ||
    event.metaKey ||
    event.ctrlKey ||
    event.altKey ||
    document.querySelector('dialog[open]')
  )
    return;
  if (event.key === '/' && event.target.tagName !== 'INPUT') {
    event.preventDefault();
    $('layout').classList.remove('detail');
    $('query').focus();
    $('query').select();
  }
  if (!results.length) return;
  if (event.target === $('query') && event.key === 'Enter') {
    const item = exactMatch ?? results[0];
    choose(item[0]);
    locateSelected();
    return;
  }
  if (event.target !== $('query') && !directory.contains(event.target)) return;
  const key = event.target.dataset.key;
  if (key && ['ArrowRight', 'ArrowLeft'].includes(event.key)) {
    event.preventDefault();
    if (expanded.has(key) !== (event.key === 'ArrowRight')) toggleBranch(event.target);
    return;
  }
  if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
  event.preventDefault();
  const direction = event.key === 'ArrowDown' ? 1 : -1;
  const position = key ? rows.findIndex((row) => row.key === key) : rows.indexOf(selected);
  let next = position < 0 ? rows.indexOf(exactMatch ?? results[0]) : position + direction;
  if (!key && position >= 0) {
    while (rows[next]?.key) next += direction;
  }
  if (!rows[next]) {
    if (position < 0) {
      choose(results[0][0]);
      locateSelected();
    }
    return;
  }
  const height = parseInt(getComputedStyle(directory).getPropertyValue('--row'));
  if (
    next * height < directory.scrollTop + 2 * height ||
    (next + 1) * height > directory.scrollTop + directory.clientHeight
  )
    list(true, next);
  if (rows[next].key) {
    $('results')
      .querySelector('[data-key="' + rows[next].key + '"]')
      ?.focus({ preventScroll: true });
  } else {
    directory.focus();
    choose(rows[next][0]);
  }
});
document.addEventListener(
  'error',
  (event) => {
    if (event.target.matches?.('.historic img')) {
      event.target.hidden = true;
      event.target.nextElementSibling.hidden = false;
    }
  },
  true,
);
document.addEventListener('click', (event) => {
  const button = event.target.closest('button');
  if (!button) return;
  const { id, tab, patch, start, kind } = button.dataset;
  if (button.dataset.key) toggleBranch(button);
  if (id) choose(+id);
  if (tab && activeTab !== tab) show(tab);
  if (kind) {
    comparisonKind = kind;
    show('compare');
  }
  if (patch || start) {
    b = patch ? +patch : latest;
    a = patch ? b - 1 : +start;
    comparisonKind = 'all';
    show('compare');
  }
});
function route() {
  const [entry, tab, start, end] = location.hash.slice(1).split('/');
  const id = entry && dictionary.has(+entry) ? +entry : dictionary.has(23911) ? 23911 : items[0][0];
  const valid = (value) => (/^(-1|\d+)$/.test(value) && +value <= latest ? +value : undefined);
  openItem(id, ['history', 'compare'].includes(tab) ? tab : 'info', valid(start), valid(end));
  if (!entry && mobile.matches) $('layout').classList.remove('detail');
  if (!results.includes(selected)) resetDirectory();
  else locateSelected();
}
window.addEventListener('hashchange', route);
route();
