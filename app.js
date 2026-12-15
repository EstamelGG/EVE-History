'use strict';
const $ = (id) => document.getElementById(id);
const languageKey = 'eve-history.language';
let language = 'zh';
try {
  if (localStorage.getItem(languageKey) === 'en') language = 'en';
} catch {
  // Local file browsing may block storage.
}
function tr(zh, en) {
  return language === 'en' ? en : zh;
}
const kindNames = {
  物品: 'Item',
  属性: 'Attribute',
  效果: 'Effect',
  文本: 'Text',
  资料: 'Data',
  图标: 'Icon',
  图标文件: 'Icon file',
  模型: 'Model',
  贴图: 'Texture',
};
function kindLabel(kind) {
  return tr(kind, Object.hasOwn(kindNames, kind) ? kindNames[kind] : kind);
}
const { items, groups, categories, patches, labels, resources, cached, current, build, pathBuild } =
  window.archive;
const fmt = (number) => number.toLocaleString('en-US', { maximumFractionDigits: 10 });
const escapeText = (value) =>
  String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
const day = (index) => (index < 0 ? tr('时间未知', 'Unknown date') : patches[index][0].slice(0, 10));
const version = (index) => (index < 0 ? patches[0][1] : patches[index][2]);
const latest = patches.length - 1;
const partSize = 500;
const gaps = patches.flatMap((patch, index) => (index && patch[1] !== version(index - 1) ? [index] : []));
function primary(zh, en) {
  return tr(zh, en) || zh || en || '';
}
function secondary(zh, en) {
  return zh && en && zh !== en ? tr(en, zh) : '';
}
function localized(value) {
  return Array.isArray(value) ? primary(value[0], value[1]) : value;
}
const fields = new Map(Object.entries({
  mass: ['质量 (kg)', 'Mass (kg)'],
  volume: ['体积 (m³)', 'Volume (m³)'],
  capacity: ['容量 (m³)', 'Capacity (m³)'],
  packagedVolume: ['包装体积 (m³)', 'Packaged volume (m³)'],
  radius: ['半径 (m)', 'Radius (m)'],
  portionSize: ['每份数量', 'Portion size'],
  basePrice: ['基础价格 (ISK)', 'Base price (ISK)'],
  techLevel: ['科技等级', 'Tech level'],
  metaLevel: ['衍生等级', 'Meta level'],
  graphicID: ['图形 ID', 'Graphic ID'],
  iconID: ['图标 ID', 'Icon ID'],
  marketGroupID: ['市场组 ID', 'Market group ID'],
  published: ['公开发行', 'Published'],
  groupID: ['组 ID', 'Group ID'],
}));
const archiveFields = new Map(Object.entries({
  名称: 'Name',
  描述: 'Description',
  收录状态: 'Listing status',
  收录图标: 'Initial icon',
  特性: 'Traits',
  蓝图: 'Blueprints',
  再处理: 'Reprocessing',
  专家系统: 'Expert systems',
}));
const translations = new Map();
for (const [zh, en, key] of Object.values(labels)) {
  if (en) translations.set(en, [zh, en]);
  if (key) translations.set(key, [zh, en]);
}
function fieldLabel(field) {
  if (archiveFields.has(field)) return tr(field, archiveFields.get(field));
  return localized(fields.get(field) || translations.get(field)) || field;
}
items.sort((left, right) => left[0] - right[0]);
const dictionary = new Map(items.map((item) => [item[0], item]));
const search = new Map(items.map(([id, zh, en]) => [id, (id + ' ' + zh + ' ' + en).toLowerCase()]));
const origin = 'https://www.hoboleaks.space/';
const remote = 'https://resources.eveonline.com/';
const hashKey = /^[a-f0-9]{2}\/[a-f0-9]{16}_[a-f0-9]{32}$/;
const itemName = (item) => escapeText(primary(item[1], item[2]) || 'Type ' + item[0]);
const thumb = (item) =>
  item[5]
    ? `<img loading="lazy" alt="" src="icons/${encodeURIComponent(item[5])}">`
    : '<span class="missing">◇</span>';
let selected,
  detail,
  events,
  a,
  b,
  activeTab = 'info';
const historyKind = new Set();
const comparisonKind = new Set();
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
function branchName(name, legacy, english) {
  return name === legacy ? [legacy, english] : name;
}
for (const item of items) {
  const [, , , category, group] = item;
  if (!categoriesByID.has(category))
    categoriesByID.set(category, {
      key: 'c' + category,
      name: branchName(categories[category], '仅历史', 'Historical only'),
      icon: item,
      groups: [],
    });
  if (!byGroup.has(group)) {
    const name = branchName(groups[group], '未归类', 'Unclassified');
    const branch = { key: 'g' + group, name, icon: item, items: [] };
    byGroup.set(group, branch);
    categoriesByID.get(category).groups.push(branch);
  }
  byGroup.get(group).items.push(item);
}
const catalog = [...categoriesByID.values()];
function sortCatalog() {
  const collator = new Intl.Collator(document.documentElement.lang, { numeric: true });
  const compareNames = (left, right) => collator.compare(localized(left.name), localized(right.name));
  catalog.sort(compareNames);
  for (const category of catalog) category.groups.sort(compareNames);
}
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
          reject(new Error('Failed to load ' + script.src));
        };
        document.head.appendChild(script);
      }),
    );
  }
  return loading.get(part).then((rows) => rows[id]);
}

function filter(locate = false, keepExpanded = false) {
  const term = $('query').value.trim().toLowerCase();
  const mode = $('filter').value;
  const matchesName = (name) => (Array.isArray(name) ? name.join(' ') : name).toLowerCase().includes(term);
  results = [];
  tree = [];
  exactMatch = undefined;
  if (!keepExpanded) expanded = term || mode ? new Set() : manual;
  for (const category of catalog) {
    const branches = [];
    const before = results.length;
    const matchCategory = !term || matchesName(category.name);
    for (const group of category.groups) {
      const matchBranch = matchCategory || matchesName(group.name);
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
        if (!keepExpanded) {
          expanded.add(category.key);
          expanded.add(group.key);
        }
        exactMatch ??= matches.find(
          ([id, zh, en]) => String(id) === term || zh.toLowerCase() === term || en.toLowerCase() === term,
        );
      }
      branches.push({ ...group, items: matches, count: matches.length });
    }
    if (branches.length) tree.push({ ...category, groups: branches, count: results.length - before });
  }
  $('count').textContent = fmt(results.length) + tr(' 件', results.length === 1 ? ' item' : ' items');
  if (keepExpanded) {
    // Keep a visible selection in view when localized categories change order.
    const item = directory.querySelector('.chosen');
    const offset = item && rows.indexOf(selected) * item.offsetHeight - directory.scrollTop;
    return flatten(item && offset >= 0 && offset < directory.clientHeight ? selected : undefined);
  }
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
  const other = escapeText(secondary(item[1], item[2]) || localized(byGroup.get(item[4]).name));
  return `<button data-id="${item[0]}" title="${itemName(item)} · ${other}" class="item ${item === selected ? 'chosen' : ''}">
    ${thumb(item)}<span><b>${itemName(item)}</b><small>${other}</small></span><code>${item[0]}</code>
    </button>`;
}

function renderBranch(branch, offset, first, last, height) {
  const { key, start, end, count, icon } = branch;
  if (end <= first || start >= last) return '';
  const name = localized(branch.name);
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
    : `<p class="empty">${tr('未找到匹配物品', 'No matching items')}</p>`;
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

function renderHero() {
  const [id, zh, en, category, group] = selected;
  const categoryName = localized(categoriesByID.get(category).name);
  const groupName = localized(byGroup.get(group).name);
  $('hero').innerHTML =
    `<button class="back" id="back">‹ ${tr('目录', 'Catalog')}</button><div class="portrait">${thumb(selected)}</div>
    <div class="title"><div class="crumb">${escapeText(categoryName)} <i>›</i> ${escapeText(groupName)} <code>Type ID ${id}</code></div>
    <h2>${itemName(selected)} <span>${escapeText(secondary(zh, en))}</span></h2></div>`;
  $('back').onclick = () => {
    $('layout').classList.remove('detail');
    locateSelected();
  };
}

let loadFailed = false;
function renderTab(attributeQuery) {
  if (!detail) {
    $('content').textContent = loadFailed
      ? tr('物品文件加载失败，请检查 data 目录。', 'Could not load item data. Check the data folder.')
      : tr('加载物品资料…', 'Loading item data…');
  } else if (activeTab === 'info') info(attributeQuery);
  else if (activeTab === 'history') historyView();
  else if (activeTab === 'compare') compare();
}

async function openItem(id, tab = 'info', from, to) {
  const item = dictionary.get(id);
  if (!item) return;
  const request = ++requestID;
  activeTab = tab;
  const resetKinds = selected !== item || !detail;
  selected = item;
  for (const button of directory.querySelectorAll('.item'))
    button.classList.toggle('chosen', Number(button.dataset.id) === id);
  for (const button of directory.querySelectorAll('.branchTitle'))
    button.classList.toggle(
      'current',
      button.dataset.key === 'c' + item[3] || button.dataset.key === 'g' + item[4],
    );
  $('layout').classList.add('detail');
  renderHero();
  $('versions').textContent = '';
  detail = null;
  loadFailed = false;
  renderTab();
  try {
    const data = await loadPart(id);
    if (request !== requestID) return;
    detail = data;
    events = makeEvents(data);
    if (resetKinds) {
      resetHistoryKinds();
      comparisonKind.clear();
    }
    const recent =
      events.findLast(
        (event) => event[1] === '图标文件' && event[3] && data[3].some((row) => row[0] === event[0]),
      ) ||
      data[3].at(-1) ||
      events.at(-1);
    b = to ?? recent?.[0] ?? latest;
    a = from ?? (recent ? b - 1 : 0);
    $('versions').textContent = new Set(events.map((entry) => entry[0])).size;
    show(tab);
  } catch (error) {
    if (request !== requestID) return;
    console.error(error);
    detail = null;
    loadFailed = true;
    renderTab();
  }
}

function show(tab, reset = true) {
  if (!detail) return;
  activeTab = tab;
  for (const button of document.querySelectorAll('nav button')) {
    const active = button.dataset.tab === tab;
    button.classList.toggle('active', active);
    button.setAttribute('aria-current', String(active));
  }
  if (reset) $('content').scrollTop = 0;
  renderTab();
  const url = '#' + selected[0] + '/' + tab + (tab === 'compare' ? '/' + a + '/' + b : '');
  if (!location.hash) history.replaceState(null, '', url);
  else if (location.hash !== url) history.pushState(null, '', url);
}

function info(attributeQuery = '') {
  const [description, properties, attributes, direct] = detail;
  const last = direct.at(-1);
  const historical = selected[3] === -1;
  const fallback = historical
    ? tr('当前静态数据未收录此物品，可查看历史变更。', 'This item is absent from the current static data. See its change history.')
    : tr('当前静态数据未提供描述。', 'The current static data contains no description.');
  const find = tr('查找属性或 ID', 'Find attribute or ID');
  const values = Object.entries(properties)
    .map(([key, value]) => {
      const display = typeof value === 'boolean'
        ? value ? tr('是', 'Yes') : tr('否', 'No')
        : key.endsWith('ID') ? value : fmt(value);
      return `<div><dt>${escapeText(fieldLabel(key))}</dt><dd>${escapeText(display)}</dd></div>`;
    })
    .join('');
  $('content').innerHTML =
    `<div class="overview"><section><div class="sectionHead"><h3>${tr('物品描述', 'Description')}</h3><code>${historical ? tr('仅历史收录', 'Historical only') : ''}</code></div>
    <div class="desc">${escapeText(localized(description)) || fallback}</div>
    ${last ? `<button class="recent" data-patch="${last[0]}">${tr('最近直接变更', 'Latest direct change')}　${day(last[0])} · ${version(last[0])} <span>${tr('对比', 'Compare')} →</span></button>` : ''}
    </section>${values ? `<section><div class="sectionHead"><h3>${tr('基础信息', 'Basic information')}</h3></div><dl>${values}</dl></section>` : ''}</div>
    ${
      attributes.length
        ? `<div class="sectionHead statsHead"><h3>${tr('Dogma 属性', 'Dogma attributes')} <small>${attributes.length}</small></h3><input type="search" id="attribute" placeholder="${find}" aria-label="${find}"></div>
    <div class="stat headings"><span>${tr('属性名称', 'Attribute')}</span><span>ID</span><span title="${tr('未换算百分比或时间单位', 'Percentages and time units are unconverted')}">${tr('原始数值', 'Raw value')}</span></div>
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
          return `<div class="stat"><span>${escapeText(primary(zh, en))} <small>${escapeText(secondary(zh, en))}</small></span><code>${id}</code><b>${fmt(value)}</b></div>`;
        })
        .join('') || `<p>${tr('没有匹配的属性', 'No matching attributes')}</p>`;
  };
  $('attribute').value = attributeQuery;
  $('attribute').oninput = update;
  update();
}

function source(index, cid = '', text = '↗') {
  const url = origin + patches[index][3] + '.html' + (/^cid-\d+$/.test(cid) ? '#' + cid : '');
  const label = tr('打开 Hoboleaks 原文', 'Open the original Hoboleaks entry') + ' · ' + day(index);
  return `<a class="source" href="${url}" title="${label}" aria-label="${label}" rel="noopener" target="_blank">${text}</a>`;
}
function isIcon(kind) {
  return kind === '图标' || kind === '图标文件';
}
function isFile(kind) {
  return ['模型', '贴图', '图标文件'].includes(kind);
}
function missingValue() {
  return `<span class="muted">${tr('未记录', 'Not recorded')}</span>`;
}
function expandLabel(field) {
  return field === '描述' ? tr('展开描述', 'Show description') : tr('展开全文', 'Show full text');
}
function valueCell(value, kind, field) {
  if (value === '') return missingValue();
  // Translate only status markers generated by the importer, never archival text.
  if (kind === '物品' && field === '收录状态') {
    if (value === '已收录') return tr(value, 'Listed');
    if (value === '未收录') return tr(value, 'Unlisted');
  }
  if (kind === '效果') {
    if (value === '有') return tr(value, 'Present');
    if (value === '无') return tr(value, 'Absent');
  }
  if (hashKey.test(value)) {
    const md5 = value.split('_')[1];
    const image = cached.includes(value) ? 'icons/' + md5 + '.png' : remote + value;
    const icon = isIcon(kind)
      ? `<div class="historic"><img alt="${tr('历史图标', 'Historical icon')}" loading="lazy" src="${image}"><small hidden>${tr('原图不可用', 'Original unavailable')}</small></div>`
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
    return `<details><summary>${expandLabel(field)}</summary>${text}</details>`;
  return text;
}

// Emit [common] or [removed, added] runs. Lines and inline tokens share
// one LCS budget per field. Beyond it, keep the common edges and replace the middle.
function diffParts(left, right, budget) {
  const parts = [];
  let start = 0, endA = left.length, endB = right.length;
  while (start < endA && start < endB && left[start] === right[start]) start++;
  while (endA > start && endB > start && left[endA - 1] === right[endB - 1]) {
    endA--;
    endB--;
  }
  if (start) parts.push([left.slice(0, start)]);
  const rows = endA - start, cols = endB - start;
  if (rows && cols && rows * cols <= budget.remaining) {
    budget.remaining -= rows * cols;
    const width = cols + 1;
    const lengths = new Uint32Array((rows + 1) * width);
    for (let i = rows - 1; i >= 0; i--) {
      for (let j = cols - 1; j >= 0; j--) {
        const pos = i * width + j;
        lengths[pos] = left[start + i] === right[start + j]
          ? 1 + lengths[pos + width + 1]
          : Math.max(lengths[pos + width], lengths[pos + 1]);
      }
    }
    let a = start, b = start;
    while (a < endA || b < endB) {
      const oldStart = a, newStart = b;
      while (a < endA && b < endB && left[a] !== right[b]) {
        const pos = (a - start) * width + b - start;
        if (lengths[pos + width] >= lengths[pos + 1]) a++;
        else b++;
      }
      // Without another match, both tails belong to the same replacement.
      if (a === endA || b === endB) {
        parts.push([left.slice(oldStart, endA), right.slice(newStart, endB)]);
        break;
      }
      if (a > oldStart || b > newStart) parts.push([left.slice(oldStart, a), right.slice(newStart, b)]);
      const common = a;
      while (a < endA && b < endB && left[a] === right[b]) {
        a++;
        b++;
      }
      parts.push([left.slice(common, a)]);
    }
  } else if (rows || cols) {
    parts.push([left.slice(start, endA), right.slice(start, endB)]);
  }
  if (endA < left.length) parts.push([left.slice(endA)]);
  return parts;
}

function inlineDiff(old, next, budget) {
  const tokens = (text) => text.match(/[a-zA-Z]+|\d+|./gsu) || [];
  let before = '', after = '';
  for (const [left, right] of diffParts(tokens(old), tokens(next), budget)) {
    const text = escapeText(left.join(''));
    if (!right) {
      before += text;
      after += text;
    } else {
      if (left.length) before += `<del>${text}</del>`;
      if (right.length) after += `<ins>${escapeText(right.join(''))}</ins>`;
    }
  }
  return [before, after];
}

function textDiff(old, next, field) {
  const lines = (value) => (value ? value.split(/\r\n?|\n/) : []);
  const left = lines(old), right = lines(next);
  // Bound DOM size for exceptionally long lists while keeping the full text.
  const compact = left.length + right.length > 4000;
  const group = (run) => (compact && run.length ? [run.join('\n')] : run);
  const budget = { remaining: compact ? 0 : 200000 };
  const cells = [];
  for (const [from, to] of diffParts(left, right, budget)) {
    const removed = group(from);
    const added = to ? group(to) : removed;
    for (let i = 0; i < Math.max(removed.length, added.length); i++) {
      const a = removed[i], b = added[i];
      if (a === b) {
        const cell = `<div class="val">${escapeText(a)}</div>`;
        cells.push(cell, cell);
        continue;
      }
      const [before, after] =
        a && b && a.length + b.length < 50000 ? inlineDiff(a, b, budget) : [escapeText(a), escapeText(b)];
      const missing = i ? '' : missingValue();
      cells.push(
        `<div class="val${a == null ? '' : ' removed'}">${old ? before : missing}</div>`,
        `<div class="val${b == null ? '' : ' added'}">${next ? after : missing}</div>`,
      );
    }
  }
  const grid = `<div class="diffLines">${cells.join('')}</div>`;
  return Math.max(old.length, next.length) > 350
    ? `<details class="textDiff"><summary>${expandLabel(field)}</summary>${grid}</details>`
    : `<div class="textDiff">${grid}</div>`;
}

function row([index, kind, field, old, next, cid, warning]) {
  const file = isFile(kind);
  const title = file ? field.split('/').at(-1) : fieldLabel(field);
  const rawField = archiveFields.has(field) ? title : field;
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
  const text = (kind === '文本' || kind === '资料') && old !== next && !hashKey.test(old) && !hashKey.test(next);
  const values = text
    ? textDiff(old, next, field)
    : `<div class="val">${valueCell(old, kind, field)}</div><div class="val new">${valueCell(next, kind, field)}${change}</div>`;
  return `<div class="diffRow">
    <div class="field">${source(index, cid)}<b title="${escapeText(rawField)}">${escapeText(title)}</b>
    <small>${escapeText(kindLabel(kind))}${file ? tr(' · 路径关联', ' · Linked by path') : title !== rawField ? ' · ' + escapeText(rawField) : ''}</small>
    ${warning ? `<small class="warning">${tr('中间记录不连续', 'Gap in intermediate records')}</small>` : ''}</div>
    ${values}</div>`;
}
function association() {
  return `<p class="muted note">${tr(
    `文件按 Build ${pathBuild} 的默认外观路径关联，旧版实际引用可能不同。哈希为归档记录的 MD5。`,
    `Files are linked by default appearance paths from Build ${pathBuild}. Older builds may have used different paths. Hashes are MD5 values from the archive.`,
  )}</p>`;
}
function resetHistoryKinds() {
  historyKind.clear();
  if (detail && $('filter').value === 'icons') {
    for (const [, kind] of events) if (isIcon(kind)) historyKind.add(kind);
  }
}

function renderKindFilters(container, kinds, selectedKinds, onChange, showCounts = false) {
  const counts = new Map();
  for (const kind of kinds) counts.set(kind, (counts.get(kind) || 0) + 1);
  // A new comparison range can remove some or all selected types.
  for (const kind of selectedKinds) if (!counts.has(kind)) selectedKinds.delete(kind);
  const options = Object.keys(kindNames).filter((kind) => counts.has(kind));
  const unknown = [...counts.keys()].filter((kind) => !Object.hasOwn(kindNames, kind)).sort();
  container.classList.add('kindFilters');
  container.setAttribute('role', 'group');
  container.setAttribute('aria-label', tr('按变更类型筛选（可多选）', 'Filter by change type (select one or more)'));
  container.innerHTML = ['', ...options, ...unknown]
    .map((kind) => {
      const key = escapeText(kind);
      const label = kind ? kindLabel(kind) : tr('全部', 'All');
      const count = showCounts ? ` <b>${fmt(kind ? counts.get(kind) : kinds.length)}</b>` : '';
      return `<button type="button" value="${key}"><span class="kindTag" data-kind="${key}">${escapeText(label)}${count}</span></button>`;
    })
    .join('');
  const buttons = container.querySelectorAll('button');
  const sync = () => {
    for (const button of buttons) {
      const active = button.value ? selectedKinds.has(button.value) : !selectedKinds.size;
      button.setAttribute('aria-pressed', String(active));
    }
  };
  sync();
  for (const button of buttons) {
    button.onclick = () => {
      const kind = button.value;
      if (!kind) selectedKinds.clear();
      else if (!selectedKinds.delete(kind)) selectedKinds.add(kind);
      sync();
      onChange();
    };
  }
}

function historyView() {
  const grouped = new Map();
  for (const entry of events) {
    const [index] = entry;
    if (!grouped.has(index)) grouped.set(index, []);
    grouped.get(index).push(entry);
  }
  const builds = [...grouped].reverse();
  const renderBuild = ([index, entries], position) => {
    const counts = new Map();
    for (const [, kind] of entries) counts.set(kind, (counts.get(kind) || 0) + 1);
    const tags = [...counts]
      .map(
        ([kind, count]) =>
          `<span class="kindTag" data-kind="${escapeText(kind)}">${escapeText(kindLabel(kind))} <b>${count}</b></span>`,
      )
      .join('');
    return `<details class="record" data-index="${index}" ${position === 0 ? 'open' : ''}><summary>
      <time>${day(index)}</time><b>Build ${version(index)}</b><span class="kindTags">${tags}</span></summary>
      <div class="origin">${patches[index][1]} → ${version(index)}　${patches[index][0].slice(11)} UTC　${source(index, '', tr('原文 ↗', 'Source ↗'))}
      <div><button data-start="${index}">${tr('与最新版本对比', 'Compare with latest')}</button><button data-patch="${index}">${tr('与前版对比 →', 'Compare with previous →')}</button></div></div>
      <div class="diffRow headings"><span>${tr('变更项', 'Field')}</span><span>${tr('变更前', 'Before')}</span><span>${tr('变更后', 'After')}</span></div>
      ${entries.map(row).join('')}</details>`;
  };
  $('content').innerHTML =
    `<div class="sectionHead historyHead"><h3 id="historyCount" aria-live="polite"></h3><div id="historyFilters"></div></div>
    <div id="historyRecords"></div>`;
  const update = () => {
    const visible = historyKind.size
      ? builds.filter(([, entries]) => entries.some(([, kind]) => historyKind.has(kind)))
      : builds;
    const count = fmt(visible.length);
    $('historyCount').textContent = tr(`${count} 个版本`, `${count} ${visible.length === 1 ? 'version' : 'versions'}`);
    const hasFiles = visible.some(([, entries]) => entries.some(([, kind]) => isFile(kind)));
    $('historyRecords').innerHTML = visible.length
      ? visible.map(renderBuild).join('') + (hasFiles ? association() : '')
      : `<p class="empty">${tr('Hoboleaks 未收录此范围的变更。', 'Hoboleaks has no recorded changes in this range.')}</p>`;
  };
  renderKindFilters($('historyFilters'), events.map(([, kind]) => kind), historyKind, update);
  update();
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
      .join('') || `<p class="empty">${tr('没有匹配的版本', 'No matching builds')}</p>`;
  const chosen = $('choices').querySelector('.picked');
  $('choices').scrollTop = term || !chosen ? 0 : chosen.offsetTop - $('choices').clientHeight / 2;
}
function pickLabel(side) {
  return tr('选择版本 ', 'Choose build ') + side.toUpperCase();
}
function pickVersion(side) {
  picking = side;
  $('pickTitle').textContent = pickLabel(side);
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
  show('compare');
};
function selector(side, index) {
  const stamp = index < 0 ? day(index) : patches[index][0].slice(0, 16).replace('T', ' ');
  return `<button class="selector" id="${side}" aria-haspopup="dialog" title="${pickLabel(side)} · UTC" aria-label="${pickLabel(side)} · ${version(index)} · ${stamp} UTC">
    <span>${side.toUpperCase()}</span><b>${version(index)}</b><time>${stamp}</time>
    <svg viewBox="0 0 16 16"><path d="m3 6 5 5 5-5"/></svg></button>`;
}

function compare() {
  const rows = netChanges(a, b, events);
  const restored = rows.filter((entry) => entry[3] === entry[4] && !entry[6]);
  const net = rows.filter((entry) => entry[3] !== entry[4] || entry[6]);
  const days = Math.abs(Date.parse(day(a)) - Date.parse(day(b))) / 86400000;
  const gap = gaps.find((index) => index > Math.min(a, b) && index <= Math.max(a, b));
  const last = events.at(-1)?.[0];
  const swap = tr('交换版本', 'Swap builds');
  const distance = `<b>${fmt(days)}</b>`;
  $('content').innerHTML = `<div class="compareTools">
    <div class="picker">${selector('a', a)}<button id="swap" title="${swap}" aria-label="${swap}"><svg viewBox="0 0 20 20"><path d="M2 6h15l-4-4M18 14H3l4 4"/></svg></button>${selector('b', b)}
    <div class="range">${Number.isFinite(days) ? tr(`相隔 ${distance} 天`, `${distance} ${days === 1 ? 'day' : 'days'} apart`) : ''}<small>UTC</small></div></div>
    <div class="chips"><div id="compareFilters"></div>${last != null ? `<button class="jump" data-patch="${last}" title="${day(last)} · Build ${version(last)}">${tr('最近变更', 'Latest change')} →</button>` : ''}</div>
    ${gap === undefined ? '' : `<p class="warning">${tr(
      `归档从 ${version(gap - 1)} 到 ${patches[gap][1]} 缺少衔接记录，仅汇总已知变更。`,
      `The archive has a gap between builds ${version(gap - 1)} and ${patches[gap][1]}. Only recorded changes are shown.`,
    )}</p>`}
    </div><div id="compareRows"></div>`;
  const update = () => {
    const visible = comparisonKind.size ? net.filter(([, kind]) => comparisonKind.has(kind)) : net;
    $('compareRows').innerHTML = `${
      a === b
        ? `<p class="empty">${tr('两侧为同一版本，请选择另一个版本。', 'Both sides show the same build. Choose a different build.')}</p>`
        : visible.length
          ? `<div class="diffRow headings"><span>${tr('变更项', 'Field')}</span><span>A　Build ${version(a)}</span><span>B　Build ${version(b)}</span></div>
      ${visible.map(row).join('')}`
          : `<p class="empty">${tr('所选区间未发现可确认的净变化。归档可能不完整。', 'No net changes could be confirmed for this range. The archive may be incomplete.')}</p>`
    }
    ${restored.length && !comparisonKind.size ? `<details class="record"><summary>${tr('已恢复原值的字段', 'Fields restored to their original values')} (${restored.length})</summary>${restored.map(row).join('')}</details>` : ''}
    ${visible.some((entry) => isFile(entry[1])) ? association() : ''}
    <p class="muted note">${tr(
      '按区间内首次旧值和末次新值汇总。点击 ↗ 查看末次记录。未出现的字段不代表已确认相同。',
      'Each field shows the first old value and the last new value in the range. Select ↗ to see the last record. Omitted fields may also have changed.',
    )}</p>`;
  };
  renderKindFilters($('compareFilters'), net.map(([, kind]) => kind), comparisonKind, update, true);
  update();
  $('a').onclick = () => pickVersion('a');
  $('b').onclick = () => pickVersion('b');
  $('swap').onclick = () => {
    [a, b] = [b, a];
    show('compare');
  };
}

$('coverage').textContent = 'Hoboleaks　' + day(0) + ' — ' + day(latest);
$('about').onclick = () => $('help').showModal();
$('currentBuild').textContent = 'Build ' + build;

// Capture the original text once. Only leaf nodes use data-en so controls keep their state.
const uiText = Array.from(document.querySelectorAll('[data-en]'), (node) => [node, node.textContent]);
function translateUI() {
  document.documentElement.lang = tr('zh-CN', 'en');
  for (const [node, zh] of uiText) node.textContent = tr(zh, node.dataset.en);
  $('language').textContent = tr('EN', '中文');
  $('language').title = tr('切换到英文', 'Switch to Chinese');
  $('about').title = tr('数据来源', 'Sources');
  $('collapse').title = tr('全部收起', 'Collapse all');
  $('reset').title = tr('重置筛选并定位当前物品', 'Reset filters and locate the current item');
  for (const id of ['language', 'about', 'collapse', 'reset']) $(id).setAttribute('aria-label', $(id).title);
  $('query').placeholder = tr('搜索目录、分组、物品或 ID', 'Category, group, item or ID');
  $('query').setAttribute('aria-label', tr('搜索目录、分组、物品或 ID', 'Search by category, group, item or ID'));
  $('filter').setAttribute('aria-label', tr('记录筛选', 'Filter items by history'));
  $('list').setAttribute('aria-label', tr('物品目录', 'Item catalog'));
  $('versionsDialog').querySelector('form button').setAttribute('aria-label', tr('关闭', 'Close'));
  $('versionQuery').placeholder = tr('输入 Build 或日期，如 2025-11', 'Build or date, e.g. 2025-11');
  $('versionQuery').setAttribute('aria-label', tr('查找版本', 'Find a build'));
  $('scope').textContent = tr(
    `${fmt(patches.length)} 组补丁对比　·　${fmt(current)} 个当前物品　·　${fmt(items.length - current)} 个仅历史物品　·　当前 Build ${build}　·　外观路径 Build ${pathBuild}`,
    `${fmt(patches.length)} patch comparisons · ${fmt(current)} current items · ${fmt(items.length - current)} historical-only items · Current build ${build} · Appearance paths from build ${pathBuild}`,
  );
  sortCatalog();
}

$('language').onclick = () => {
  language = language === 'zh' ? 'en' : 'zh';
  try {
    localStorage.setItem(languageKey, language);
  } catch {
    // Keep the choice for this session even if storage is unavailable.
  }
  const content = $('content');
  const scroll = content.scrollTop;
  const attributeQuery = $('attribute')?.value;
  // Language never changes the order of records or nested text differences.
  const open = Array.from(content.querySelectorAll('details'), (node) => node.open);
  translateUI();
  filter(false, true);
  renderHero();
  renderTab(attributeQuery);
  content.querySelectorAll('details').forEach((node, index) => {
    node.open = open[index];
  });
  content.scrollTop = scroll;
  if ($('versionsDialog').open) {
    $('pickTitle').textContent = pickLabel(picking);
    renderChoices();
  }
};
translateUI();

function resetDirectory() {
  $('query').value = $('filter').value = '';
  resetHistoryKinds();
  if (detail && activeTab === 'history') historyView();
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
  resetHistoryKinds();
  if (detail && activeTab === 'history') historyView();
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
  const { id, tab, patch, start } = button.dataset;
  if (button.dataset.key) toggleBranch(button);
  if (id) choose(+id);
  if (tab && activeTab !== tab) show(tab);
  if (patch || start) {
    b = patch ? +patch : latest;
    a = patch ? b - 1 : +start;
    comparisonKind.clear();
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
