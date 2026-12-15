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
  资源变化: 'Resource changes',
  资源对比: 'Resource comparison',
  全部已采集: 'All collected builds',
};
function kindLabel(kind) {
  return tr(kind, Object.hasOwn(kindNames, kind) ? kindNames[kind] : kind);
}
const { items, groups, categories, patches, labels, resources, cached, current, build } =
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
const reports = new Map();
const resourceChanges = new Set();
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
    const kind = /\.png$/i.test(path) ? '图标文件' : path.endsWith('.gr2') ? '模型' : '贴图';
    return entries.map(([index, old, next, cid]) => [index, kind, path, old, next, cid]);
  });
  return data[3].concat(observations)
    .filter(([, kind, , old, next]) => {
      if (!isIcon(kind) || !old || !next) return true;
      if (hashKey.test(old) && hashKey.test(next)) return old.slice(-32) !== next.slice(-32);
      return old !== next;
    })
    .sort((left, right) => left[0] - right[0]);
}

function renderHero() {
  const [id, zh, en, category, group] = selected;
  const categoryName = localized(categoriesByID.get(category).name);
  const groupName = localized(byGroup.get(group).name);
  $('hero').innerHTML =
    `<button class="back" id="back">‹ ${tr('目录', 'Catalog')}</button><div class="portrait">${thumb(selected)}</div>
    <div class="title"><div class="crumb">${escapeText(categoryName)} <i>›</i> ${escapeText(groupName)} <code>Type ID ${id}</code></div>
    <h2>${itemName(selected)} <span>${escapeText(secondary(zh, en))}</span></h2></div>
    <button id="locate">${tr('定位到目录', 'Locate in catalog')} ↙</button>`;
  $('locate').onclick = () => {
    if (results.includes(selected)) locateSelected();
    else resetDirectory();
    directory.focus({ preventScroll: true });
  };
  $('back').onclick = () => {
    $('layout').classList.remove('detail');
    if (results.includes(selected)) locateSelected();
  };
}

let loadFailed = false;
// Keep column headers below filters when the chip rows wrap or the language changes.
const toolbarObserver = new ResizeObserver(([entry]) => {
  if (entry.target.isConnected)
    $('content').style.setProperty('--tools-height', entry.target.offsetHeight + 'px');
});
function watchToolbar() {
  toolbarObserver.disconnect?.();
  const toolbar = $('content').querySelector('.pinned');
  if (toolbar) toolbarObserver.observe(toolbar);
}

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
    reports.clear();
    resourceChanges.clear();
    for (const [key, report] of Object.entries(data[5] || {})) {
      const index = Number(key);
      if (!patches[index] || report?.before?.build !== patches[index][1] || report.after?.build !== version(index)) continue;
      if (!Object.hasOwn(reportStates, report.status) || !Array.isArray(report.files)) continue;
      reports.set(index, report);
      if (report.fleet && resourceChanged(report)) resourceChanges.add(index);
    }
    if (resetKinds) {
      resetHistoryKinds();
      comparisonKind.clear();
    }
    const recent =
      events.findLast(
        (event) => event[1] === '图标文件' && event[3] && data[3].some((row) => row[0] === event[0]),
      ) ||
      data[3].findLast((entry) => events.includes(entry)) ||
      events.at(-1);
    const recorded = new Set([...events.map(([index]) => index), ...resourceChanges]);
    b = to ?? recent?.[0] ?? (reports.size ? Math.max(...reports.keys()) : latest);
    a = from ?? (recent || reports.size ? b - 1 : 0);
    $('versions').textContent = recorded.size;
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
        ? `<div class="pinned"><div class="sectionHead statsHead"><h3>${tr('Dogma 属性', 'Dogma attributes')} <small>${attributes.length}</small></h3><input type="search" id="attribute" placeholder="${find}" aria-label="${find}"></div>
    <div class="stat headings"><span>${tr('属性名称', 'Attribute')}</span><span>ID</span><span title="${tr('未换算百分比或时间单位', 'Percentages and time units are unconverted')}">${tr('原始数值', 'Raw value')}</span></div>
    </div><div id="dogma"></div>`
        : ''
    }`;
  watchToolbar();
  if (!attributes.length) return;
  const update = () => {
    const term = $('attribute').value.toLowerCase();
    if ($('content').scrollTop > $('dogma').offsetTop) $('content').scrollTop = $('dogma').offsetTop - $('attribute').closest('.pinned').offsetHeight;
    $('dogma').innerHTML =
      attributes
        .filter(([id]) => (id + ' ' + labels[id].join(' ')).toLowerCase().includes(term))
        .map(([id, value]) => {
          const [zh, en] = labels[id];
          return `<div class="stat"><span>${escapeText(primary(zh, en))} <small>${escapeText(secondary(zh, en))}</small></span><code>${id}</code><b>${fmt(value)}</b></div>`;
        })
        .join('') || `<p class="empty">${tr('没有匹配的属性', 'No matching attributes')}</p>`;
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
// Only explicit size queries need an online index. Keep one build's sizes.
const pendingBuildIndexes = new Map();
let lastBuildIndex;
async function loadBuildIndex(buildNumber) {
  const id = Number(buildNumber);
  if (!Number.isSafeInteger(id) || id <= 0) throw new Error('Invalid build');
  if (lastBuildIndex?.id === id) return lastBuildIndex;
  if (!pendingBuildIndexes.has(id)) {
    const request = fetchBuildIndex(id).finally(() => pendingBuildIndexes.delete(id));
    pendingBuildIndexes.set(id, request);
  }
  return pendingBuildIndexes.get(id);
}
async function fetchBuildIndex(id) {
  const signal = AbortSignal.timeout(30000);
  const read = async (path) => {
    const response = await fetch('https://binaries.eveonline.com/' + path, { signal });
    if (!response.ok) throw new Error('HTTP ' + response.status);
    return (await response.text()).toLowerCase();
  };
  const manifest = await read(`eveonline_${id}.txt`);
  const entry = manifest.match(/^app:\/resfileindex\.txt,([^,\r\n]+),([a-f0-9]{32}),\d+(?:,\d+){0,3},?$/m);
  if (!entry || !hashKey.test(entry[1]) || !entry[1].endsWith('_' + entry[2]))
    throw new Error('Invalid resource manifest');
  const index = await read(entry[1]);
  const sizes = new Map();
  // Paths may contain commas. Original bytes follow the MD5, before optional transfer size and flags.
  const line = /^res:\/(.+),([^,\r\n]+),([a-f0-9]{32}),(\d+)(?:,\d+){0,2},?$/gm;
  for (const [, , key, md5, raw] of index.matchAll(line)) {
    if (!hashKey.test(key) || !key.endsWith('_' + md5)) continue;
    const bytes = Number(raw);
    if (!Number.isSafeInteger(bytes)) continue;
    sizes.set(md5, bytes);
  }
  if (!sizes.size) throw new Error('Empty resource index');
  lastBuildIndex = { id, sizes };
  for (const label of document.querySelectorAll('.fileSize[data-md5]')) {
    const { md5, sizeBuild } = label.dataset;
    if (sizes.has(md5) || Number(sizeBuild) === id) label.outerHTML = fileSizeLabel(md5, sizeBuild);
  }
  return lastBuildIndex;
}

const sizeUnits = ['B', 'KiB', 'MiB', 'GiB'];
const sizeNumbers = {
  zh: new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 }),
  en: new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 }),
};
function fileBytes(md5, index = lastBuildIndex) {
  const bytes = window.archive.fileSizes?.[md5];
  if (Number.isSafeInteger(bytes) && bytes >= 0) return bytes;
  // Keep only sizes actually displayed across builds.
  const found = index?.sizes.get(md5);
  if (found !== undefined) (window.archive.fileSizes ??= {})[md5] = found;
  return found;
}
function fileSizeLabel(md5, buildNumber, bytes = fileBytes(md5)) {
  if (bytes === undefined) {
    const id = Number(buildNumber);
    if (lastBuildIndex?.id === id)
      return `<small class="fileSize" data-md5="${md5}">${tr('未查到大小', 'Size not found')}</small>`;
    if (Number.isSafeInteger(id) && id > 0)
      return `<button type="button" class="fileSize" data-md5="${md5}" data-size-build="${id}" title="Build ${id}">${tr('查询大小', 'Check size')}</button>`;
    return `<small class="fileSize" data-md5="${md5}">${tr('大小未知', 'Size unknown')}</small>`;
  }
  let size = bytes;
  let unit = 0;
  while (size >= 1024 && unit < sizeUnits.length - 1) {
    size /= 1024;
    unit++;
  }
  const number = sizeNumbers[language];
  const exact = number.format(bytes) + tr(' 字节', bytes === 1 ? ' byte' : ' bytes');
  return `<small class="fileSize" title="${exact}">${number.format(size)} ${sizeUnits[unit]}</small>`;
}
async function queryFileSize(button) {
  const { md5, sizeBuild } = button.dataset;
  button.disabled = true;
  button.textContent = tr('查询中…', 'Checking…');
  try {
    if (fileBytes(md5) === undefined) fileBytes(md5, await loadBuildIndex(sizeBuild));
    if (button.isConnected) button.outerHTML = fileSizeLabel(md5, sizeBuild);
  } catch {
    button.disabled = false;
    button.textContent = tr('查询失败，重试', 'Failed · Retry');
  }
}
function resourceLink(key, buildNumber, icon, bytes) {
  const md5 = key.slice(-32);
  // A matching archive row can reuse the size even when its report is collapsed.
  if (Number.isSafeInteger(bytes) && bytes >= 0) (window.archive.fileSizes ??= {})[md5] = bytes;
  const url = remote + key;
  const image = icon && cached.includes(key) ? 'icons/' + md5 + '.png' : url;
  const picture = icon
    ? `<a class="historic" href="${url}" target="_blank" rel="noopener"><img alt="${tr('历史图标', 'Historical icon')}" loading="lazy" src="${image}"><small hidden>${tr('原图不可用', 'Original unavailable')}</small></a>`
    : '';

  return picture + fileSizeLabel(md5, buildNumber, bytes) +
    `<a class="hash" href="${url}" target="_blank" rel="noopener" title="${key}">${md5} ↗</a>`;
}
function valueCell(value, kind, field, buildNumber) {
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
  if (hashKey.test(value)) return resourceLink(value, buildNumber, isIcon(kind));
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

function row([index, kind, field, old, next, cid, warning], covered = false) {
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
  const before = activeTab === 'compare' ? version(a) : patches[index][1];
  const after = activeTab === 'compare' ? version(b) : patches[index][2];
  const values = text
    ? textDiff(old, next, field)
    : `<div class="val">${valueCell(old, kind, field, before)}</div><div class="val new">${valueCell(next, kind, field, after)}${change}</div>`;
  return `<div class="diffRow${covered ? ' covered' : ''}">
    <div class="field">${source(index, cid)}<b title="${escapeText(rawField)}">${escapeText(title)}</b>
    ${file ? `<code class="fullPath" tabindex="0">${escapeText(field)}</code>` : ''}
    <small>${escapeText(kindLabel(kind))}${file ? tr(' · 路径关联', ' · Linked by path') : title !== rawField ? ' · ' + escapeText(rawField) : ''}</small>
    ${warning ? `<small class="warning">${tr('中间记录不连续', 'Gap in intermediate records')}</small>` : ''}</div>
    ${values}</div>`;
}
function association() {
  return `<p class="muted note">${tr(
    '文件行按路径关联，旧值可能来自上次观测。哈希为 MD5，路径相同不能证明该版本实际使用了此文件。',
    'File rows are linked by path. Earlier MD5 values may come from the last observation. A matching path alone does not establish use in that build.',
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
  container.innerHTML = `<small>${tr('多选', 'Multi-select')}</small>` + ['', ...options, ...unknown]
    .map((kind) => {
      const key = escapeText(kind);
      const all = counts.has('全部已采集') ? tr('全部变更', 'All changes') : tr('全部', 'All');
      const label = kind ? kindLabel(kind) : all;
      const count = kind === '全部已采集' ? ` <b>${fmt(reports.size)}</b>`
        : showCounts ? ` <b>${fmt(kind ? counts.get(kind) : kinds.length)}</b>` : '';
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

function isIconChange([, kind, field, old, next]) {
  if (old === next) return false;
  if (kind === '图标文件') return hashKey.test(old) && hashKey.test(next) && old.slice(-32) !== next.slice(-32);
  return kind === '图标' && field.toLowerCase() === 'iconid' && Boolean(old && next);
}

const reportStates = {
  pending: ['待采集', 'Pending'],
  ok: ['解析完整', 'Complete'],
  partial: ['部分解析', 'Partial'],
  unavailable: ['历史数据不可用', 'Unavailable'],
  not_applicable: ['不适用', 'Not applicable'],
};
const fileStates = {
  changed: ['变化', 'Changed'],
  added: ['新增', 'Added'],
  removed: ['移除', 'Removed'],
  unknown: ['未确认', 'Unconfirmed'],
  same: ['未变', 'Unchanged'],
};

function protectedBuilds(report) {
  if (report?.fleet !== true || report.status !== 'unavailable' || !Array.isArray(report.protectedBuilds)) return [];
  return [...new Set(report.protectedBuilds)].filter((build) =>
    Number.isSafeInteger(build) && (build === report.before.build || build === report.after.build));
}

function protectedTag(builds) {
  return `<span class="kindTag" data-state="protected">${tr('官方索引受保护', 'Official index protected')} · ${builds.map((build) => 'Build ' + build).join(' / ')}</span>`;
}

function fileState([, old, next], report) {
  if (protectedBuilds(report).length) return 'unknown';
  if (report.fleet && (report.before.present == null || report.after.present == null)) return 'unknown';
  if (hashKey.test(old) && hashKey.test(next)) return old.slice(-32) === next.slice(-32) ? 'same' : 'changed';
  if (report.status === 'ok') {
    if (old === null && hashKey.test(next)) return 'added';
    if (next === null && hashKey.test(old)) return 'removed';
  }
  return 'unknown';
}

function resourceChanged(report) {
  if (protectedBuilds(report).length) return false;
  const { before, after } = report;
  if (before.present == null || after.present == null) return false;
  if (report.files.some((file) => ['added', 'removed', 'changed'].includes(fileState(file, report)))) return true;
  if (!before.present || !after.present) return false;
  if (report.status === 'ok' && before.materialSetID !== after.materialSetID) return true;
  return ['dna', 'materialSetID', 'graphicID', 'iconPath'].some((key) =>
    before[key] != null && after[key] != null && before[key] !== after[key]) ||
    (hashKey.test(before.icon) && hashKey.test(after.icon) && before.icon.slice(-32) !== after.icon.slice(-32));
}

function fileCategory(path) {
  if (/\.(gr2|wbg|obj)$/.test(path)) return kindLabel('模型');
  if (/\.(dds|png|tga|jpg|cube)$/.test(path)) return kindLabel('贴图');
  if (path.endsWith('.black')) return 'BLACK';
  return tr('其他', 'Other');
}

// The patch index disambiguates repeated builds. Never join observations across a gap.
function patchReport(index) {
  const report = reports.get(index);
  if (!report) return;
  if (activeTab !== 'compare' || a < b) return report;
  return {
    ...report,
    before: report.after,
    after: report.before,
    files: report.files.map(([path, old, next, left, right, origin]) => [path, next, old, right, left, origin]),
  };
}

function downloadReport(index, report) {
  const typeID = selected[0];
  const data = {
    typeID, patchIndex: index, patch: patches[index], ...report,
    files: report.files.map((file) => {
      const [path, old, next, left, right, source] = file;
      const resource = (key, bytes) => hashKey.test(key)
        ? { key, md5: key.slice(-32), bytes, url: remote + key }
        : null;
      return { path, source, change: fileState(file, report), before: resource(old, left), after: resource(next, right) };
    }),
  };
  const link = document.createElement('a');
  link.download = `eve-${typeID}-${index}-${report.before.build}-${report.after.build}.json`;
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json;charset=utf-8' });
  link.href = URL.createObjectURL(blob);
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function fileLabel(path) {
  return `<strong class="fileName">${escapeText(path.split('/').at(-1))}</strong>
    <span class="fullPath" tabindex="0" title="${escapeText(path)}">${escapeText(path)}</span>`;
}

function appearanceSide(side, label, status, showPath, archiveIcon) {
  const { build, icon, graphicID, iconID, dna, materialSetID, verified } = side;
  if (side.present === false || side.present === null) {
    const message = side.present === false
      ? tr('该版类型表未收录此船', 'Ship absent from this build’s type table')
      : tr('同版类型数据缺失，收录情况未知', 'Build type data missing, ship presence unknown');
    return `<div class="lookSide"><b>${label} · Build ${build}</b><p class="presence" data-present="${side.present}">${message}</p></div>`;
  }
  const fallback = !icon && archiveIcon;
  const evidence = fallback
    ? tr('仅有归档图标，关联未核实', 'Archive icon only, association unverified')
    : verified
    ? tr('同版类型表与图标索引已核实', 'Icon verified against build type and resource data')
    : tr('图标关联未核实', 'Icon association unverified');
  const picture = fallback ? resourceLink(archiveIcon, build, true)
    : hashKey.test(icon) ? resourceLink(icon, build, true, side.iconBytes ?? undefined) : missingValue();
  const material = materialSetID != null
    ? `<span class="kindTag">${tr('材料集覆盖', 'Material override')} #${escapeText(materialSetID)}</span>`
    : status === 'ok' ? `<small>${tr('无材料集覆盖', 'No material override')}</small>` : '';
  return `<div class="lookSide${fallback || hashKey.test(icon) ? ' withIcon' : ''}">
    <b>${label} · Build ${build}</b>
    <div class="dna">${tr('默认 DNA', 'Default DNA')} <code>${escapeText(dna) || tr('未记录', 'Not recorded')}</code></div>
    <div class="lookIcon">${side.present && !icon && !fallback ? tr('图标数据缺失', 'Icon data missing') : picture}</div>
    ${showPath && side.iconPath ? `<code class="iconPath">${fileLabel(side.iconPath)}</code>` : ''}
    <small class="evidence ${verified && !fallback ? 'up' : 'uncertain'}">${side.present ? tr('同版已收录 · ', 'Ship listed · ') : ''}${evidence}</small>
    <div class="ids">${fieldLabel('graphicID')} <code>${escapeText(graphicID ?? '—')}</code>
      ${iconID != null ? ` · ${fieldLabel('iconID')} <code>${escapeText(iconID)}</code>` : ''}</div>
    ${material}
  </div>`;
}

function renderResources(panel, report) {
  const protectedIDs = protectedBuilds(report);
  const counts = new Map();
  const categories = new Map();
  const changes = [], same = [];
  for (const file of report.files) {
    const [path, old, next, left, right, source] = file;
    const state = fileState(file, report);
    const category = fileCategory(path);
    counts.set(state, (counts.get(state) || 0) + 1);
    categories.set(category, (categories.get(category) || 0) + 1);
    const cell = (key, bytes, side) => {
      if (protectedIDs.includes(side.build)) return tr('官方索引受保护', 'Official index protected');
      if (side.present === false) return tr('未收录此船', 'Ship absent');
      if (side.present === null) return tr('数据缺失', 'Missing data');
      if (!hashKey.test(key)) return state === 'unknown' ? localized(fileStates.unknown) : '—';
      return resourceLink(key, side.build, false, bytes ?? undefined);
    };
    const list = state === 'same' ? same : changes;
    list.push(`<li><div><span class="kindTag" data-state="${state}">${localized(fileStates[state])}</span>
      ${fileLabel(path)}<small>${category} · ${escapeText(source)}</small></div>
      <div>${cell(old, left, report.before)}</div><div>${cell(next, right, report.after)}</div></li>`);
  }
  const summary = Object.keys(fileStates).filter((key) => counts.has(key))
    .map((key) => `<span class="kindTag" data-state="${key}">${localized(fileStates[key])} <b>${counts.get(key)}</b></span>`);
  panel.innerHTML = `<div class="lookBar"><b>${tr('资源', 'Resources')} · ${report.files.length}</b>${summary.join('')}
    ${[...categories].map(([name, count]) => `<small>${name} ${count}</small>`).join('')}</div>
    <div class="resourceHead"><span>${tr('文件与来源', 'File and source')}</span><span>Build ${report.before.build} · ${tr('大小', 'Size')} / MD5</span><span>Build ${report.after.build} · ${tr('大小', 'Size')} / MD5</span></div>
    ${changes.length ? `<ul>${changes.join('')}</ul>` : ''}
    ${same.length ? `<details class="unchanged"><summary>${tr('未变资源', 'Unchanged resources')} (${same.length})</summary><ul>${same.join('')}</ul></details>` : ''}`;
}

function appearance(index, report, iconRow) {
  const protectedIDs = protectedBuilds(report);
  const comparing = activeTab === 'compare';
  if (protectedIDs.length) {
    const sides = [report.before, report.after];
    const hasEvidence = sides.some((side) => !protectedIDs.includes(side.build) && typeof side.present === 'boolean');
    // The first warning describes the protected index. The rest belong to the self-comparison.
    const diagnostics = report.sideStatus ? report.warnings?.slice(1) : null;
    const labels = comparing ? ['A', 'B'] : [tr('变更前', 'Before'), tr('变更后', 'After')];
    const renderSide = (side, i) => protectedIDs.includes(side.build)
      ? `<div class="lookSide"><b>${labels[i]} · Build ${side.build}</b>
          <p class="presence uncertain">${tr('官方索引受保护，收录情况未知', 'Official index protected. Ship presence unknown.')}</p></div>`
      : appearanceSide(side, labels[i], report.sideStatus ?? report.status, true);
    return `<details open class="appearance" data-index="${index}">
      <summary>${tr('默认外观与资源对比', 'Default appearance and resources')} ${protectedTag(protectedIDs)}</summary>
      <div class="lookBody">
        ${hasEvidence ? `<div class="lookSides">${sides.map(renderSide).join('')}</div>` : ''}
        ${report.files.length ? '<div class="lookResources"></div>' : ''}
        <div class="lookBar">
          <span>${tr('无法比较这两个版本的默认外观和资源。', 'Default appearance and resources cannot be compared across these builds.')}
            ${hasEvidence ? tr('单侧资料仅适用于该版本。', 'Single-build data applies only to that build.') : ''}</span>
          <button type="button" data-export="${index}">${tr('导出 JSON', 'Export JSON')}</button>
        </div>
        ${diagnostics?.length ? `<div class="uncertain">${tr('单侧解析诊断', 'Single-build diagnostics')}
          ${diagnostics.map((warning) => `<p>${escapeText(warning)}</p>`).join('')}</div>` : ''}
      </div></details>`;
  }
  const status = report?.status ?? 'pending';
  const notes = {
    pending: tr('仅有归档变更记录，该补丁尚未采集默认外观。', 'Only archive changes are available. Default appearance data is pending for this patch.'),
    ok: tr('按两侧 Build 的默认 DNA 与资源索引比对。文件变化不代表图标发生变化。', 'Compared using each build’s default DNA and resource index. File changes do not imply an icon change.'),
    partial: tr('仅部分资料可核实。所列路径不能确认全部引用，缺失项不能判定为新增或移除。', 'Resource references are only partially verified. Missing entries cannot establish additions or removals.'),
    unavailable: tr('缺少两侧历史图形依据，无法确认默认外观或资源引用。', 'Historical graphics evidence is unavailable for both builds. Default appearance and resource use are unconfirmed.'),
    not_applicable: tr('此版本对不适用默认外观比对。', 'Default appearance comparison does not apply to this pair.'),
  };
  const before = report?.before ?? { build: patches[index][1] };
  const after = report?.after ?? { build: version(index) };
  const commonPath = before.iconPath && before.iconPath === after.iconPath ? before.iconPath : '';
  const archivedPath = iconRow ? 'res:/' + iconRow[2].replace(/^res:\//i, '') : '';
  const warnings = report?.warnings || [];
  const sameIcon = report?.fleet && before.present && after.present && hashKey.test(before.icon) &&
    hashKey.test(after.icon) && before.icon.slice(-32) === after.icon.slice(-32);
  return `<details open class="appearance" data-index="${index}">
    <summary>${tr('默认外观与资源对比', 'Default appearance and resources')}
      <span class="kindTag" data-state="${status}">${localized(reportStates[status])}</span>
      ${sameIcon ? `<span class="kindTag">${tr('图标内容未变', 'Icon content unchanged')}</span>` : ''}</summary>
    <div class="lookBody">
      <div class="lookSides">${appearanceSide(before, comparing ? 'A' : tr('变更前', 'Before'), status, !commonPath, iconRow?.[3])}
        ${appearanceSide(after, comparing ? 'B' : tr('变更后', 'After'), status, !commonPath, iconRow?.[4])}</div>
      ${commonPath && commonPath !== archivedPath ? `<code class="iconPath">${fileLabel(commonPath)}</code>` : ''}
      ${iconRow ? `<code class="iconPath">${source(index, iconRow[5])} ${tr('归档路径', 'Archive path')} · ${fileLabel(archivedPath)}</code>` : ''}
      ${report?.files.length ? '<div class="lookResources"></div>' : ''}
      <div class="lookBar"><span>${notes[status]}</span>${report ? `<button type="button" data-export="${index}">${tr('导出 JSON', 'Export JSON')}</button>` : ''}</div>
      ${warnings.length ? `<div class="uncertain">${tr('解析诊断', 'Diagnostics')} · ${patches[index][1]} → ${version(index)}
        ${warnings.map((warning) => `<p>${escapeText(warning)}</p>`).join('')}</div>` : ''}
    </div></details>`;
}

function changeTable(entries, index, showReport = true) {
  const comparing = activeTab === 'compare';
  const before = comparing ? 'A　Build ' + version(a) : tr('变更前', 'Before');
  const after = comparing ? 'B　Build ' + version(b) : tr('变更后', 'After');
  let panel = '', covered;
  if (index != null && showReport) {
    const report = patchReport(index);
    if (report || (!comparing && entries.some(isIconChange))) {
      const icons = entries.filter((entry) => entry[1] === '图标文件' && isIconChange(entry));
      // Only fill an absent picture from an unambiguous, compatible patch observation.
      // Export the collector's evidence unchanged, including any null icon.
      covered = icons.find(([, , path, old, next, , gap]) => {
        if (gap) return false;
        const matches = (side, key) => {
          if (report?.fleet) return side.present === true && side.icon === key;
          if (side?.icon) return side.icon === key;
          return icons.length === 1 && (!side?.iconPath || side.iconPath === 'res:/' + path.replace(/^res:\//i, ''));
        };
        return matches(report?.before, old) && matches(report?.after, next);
      });
      panel = appearance(index, report, covered);
    }
  }
  if (!entries.length) return panel;
  return panel + `<div class="diffRow headings${covered && entries.length === 1 ? ' covered' : ''}">
    <span>${tr('变更项', 'Field')}</span><span>${before}</span><span>${after}</span></div>` +
    entries.map((entry) => row(entry, entry === covered)).join('');
}

// Populate long lists only on demand. Parent records and text diffs toggle independently.
function fillAppearance(target) {
  const panel = target.querySelector('.lookResources');
  if (panel && !panel.hasChildNodes()) renderResources(panel, patchReport(Number(target.dataset.index)));
}
$('content').addEventListener('toggle', ({ target }) => {
  if (!target.open || !target.isConnected) return;
  if (target.matches('.record')) {
    const panel = target.querySelector('.appearance[open]');
    if (panel) fillAppearance(panel);
  } else if (target.matches('.appearance') && !target.closest('.record:not([open])')) {
    fillAppearance(target);
  }
}, true);

function historyView() {
  const grouped = new Map();
  for (const entry of events) {
    const [index] = entry;
    if (!grouped.has(index)) grouped.set(index, []);
    grouped.get(index).push(entry);
  }
  // Keep patch evidence separate from archive events and range aggregation.
  const fleet = [...reports.values()].some((report) => report.fleet);
  for (const index of reports.keys()) if (fleet && !grouped.has(index)) grouped.set(index, []);
  const builds = [...grouped].sort(([left], [right]) => right - left);
  const renderBuild = ([index, entries], position) => {
    const counts = new Map();
    for (const [, kind] of entries) counts.set(kind, (counts.get(kind) || 0) + 1);
    const report = reports.get(index);
    const protectedIDs = protectedBuilds(report);
    if (report?.fleet && !protectedIDs.length) counts.set(resourceChanges.has(index) ? '资源变化' : '资源对比', 1);
    const tags = [...counts]
      .map(
        ([kind, count]) =>
          `<span class="kindTag" data-kind="${escapeText(kind)}">${escapeText(kindLabel(kind))} <b>${count}</b></span>`,
      )
      .join('');
    return `<details class="record" data-index="${index}" ${position === 0 ? 'open' : ''}><summary>
      <time>${day(index)}</time><b>${version(index)}</b><span class="kindTags">${protectedIDs.length ? protectedTag(protectedIDs) : ''}${tags}</span></summary>
      <div class="origin">${patches[index][1]} → ${version(index)}　${patches[index][0].slice(11)} UTC　${source(index, '', tr('原文 ↗', 'Source ↗'))}
      <div><button data-start="${index}">${tr('与最新版本对比', 'Compare with latest')}</button><button data-patch="${index}">${tr('与前版对比 →', 'Compare with previous →')}</button></div></div>
      ${changeTable(entries, index)}</details>`;
  };
  $('content').innerHTML =
    `<div class="pinned"><div class="sectionHead historyHead"><h3 id="historyCount" aria-live="polite"></h3><div id="historyFilters"></div></div>
    <div class="historyColumns"><span>${tr('日期', 'Date')} · UTC</span><span>Build</span><span>${tr('变更类型 · 条目数', 'Change type · Entries')}</span></div></div>
    <div id="historyRecords"></div>`;
  const update = () => {
    const visible = builds.filter(([index, entries]) => {
      if (!historyKind.size) return entries.length || resourceChanges.has(index);
      return (historyKind.has('全部已采集') && reports.has(index)) ||
        (historyKind.has('资源变化') && resourceChanges.has(index)) ||
        entries.some(([, kind]) => historyKind.has(kind));
    });
    $('content').scrollTop = 0;
    const count = fmt(visible.length);
    $('historyCount').textContent = tr(`${count} 个版本`, `${count} ${visible.length === 1 ? 'version' : 'versions'}`);
    const hasFiles = visible.some(([, entries]) => entries.some(([, kind]) => isFile(kind)));
    $('historyRecords').innerHTML = visible.length
      ? visible.map(renderBuild).join('') + (hasFiles ? association() : '')
      : `<p class="empty">${fleet
        ? tr('没有已确认的变更。选择“全部已采集”查看各版本的资源对比。', 'No confirmed changes. Select All collected builds to view resource comparisons.')
        : tr('Hoboleaks 未收录此范围的变更。', 'Hoboleaks has no recorded changes in this range.')}</p>`;
  };
  watchToolbar();
  const kinds = events.map(([, kind]) => kind);
  if (resourceChanges.size) kinds.push('资源变化');
  if (fleet) kinds.push('全部已采集');
  renderKindFilters($('historyFilters'), kinds, historyKind, update);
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
  for (const index of reports.keys()) {
    related.add(index);
    if (!gaps.includes(index)) related.add(index - 1);
  }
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
  const patchIndex = Math.abs(a - b) === 1 && gap === undefined ? Math.max(a, b) : null;
  const report = reports.get(patchIndex);
  const resourceKind = report?.fleet ? (resourceChanges.has(patchIndex) ? '资源变化' : '资源对比') : null;
  const last = events.at(-1)?.[0];
  const swap = tr('交换版本', 'Swap builds');
  const distance = `<b>${fmt(days)}</b>`;
  $('content').innerHTML = `<div class="compareTools pinned">
    <div class="picker">${selector('a', a)}<button id="swap" title="${swap}" aria-label="${swap}"><svg viewBox="0 0 20 20"><path d="M2 6h15l-4-4M18 14H3l4 4"/></svg></button>${selector('b', b)}
    <div class="range">${Number.isFinite(days) ? tr(`相隔 ${distance} 天`, `${distance} ${days === 1 ? 'day' : 'days'} apart`) : ''}<small>UTC</small></div></div>
    <div class="chips"><div id="compareFilters"></div>${last != null ? `<button class="jump" data-patch="${last}" title="${day(last)} · Build ${version(last)}">${tr('最近变更', 'Latest change')} →</button>` : ''}</div>
    ${gap === undefined ? '' : `<p class="warning">${tr(
      `归档从 ${version(gap - 1)} 到 ${patches[gap][1]} 缺少衔接记录，仅汇总已知变更。`,
      `The archive has a gap between builds ${version(gap - 1)} and ${patches[gap][1]}. Only recorded changes are shown.`,
    )}</p>`}
    </div><div id="compareRows"></div>`;
  const update = () => {
    $('content').scrollTop = 0;
    const visible = comparisonKind.size ? net.filter(([, kind]) => comparisonKind.has(kind)) : net;
    const showReport = report && (!comparisonKind.size || comparisonKind.has(resourceKind) || visible.some(isIconChange));
    $('compareRows').innerHTML = `${
      a === b
        ? `<p class="empty">${tr('两侧为同一版本，请选择另一个版本。', 'Both sides show the same build. Choose a different build.')}</p>`
        : visible.length || showReport
          ? changeTable(visible, patchIndex, Boolean(showReport))
          : `<p class="empty">${tr('所选区间未发现可确认的净变化。归档可能不完整。', 'No net changes could be confirmed for this range. The archive may be incomplete.')}</p>`
    }
    ${restored.length && !comparisonKind.size ? `<details class="record"><summary>${tr('已恢复原值的字段', 'Fields restored to their original values')} (${restored.length})</summary>${restored.map((entry) => row(entry)).join('')}</details>` : ''}
    ${visible.some((entry) => isFile(entry[1])) ? association() : ''}
    <p class="muted note">${tr(
      '按区间内首次旧值和末次新值汇总。点击 ↗ 查看末次记录。未出现的字段不代表已确认相同。',
      'Each field shows the first old value and the last new value in the range. Select ↗ to see the last record. Omitted fields may also have changed.',
    )}</p>`;
  };
  watchToolbar();
  const kinds = net.map(([, kind]) => kind);
  if (resourceKind) kinds.push(resourceKind);
  renderKindFilters($('compareFilters'), kinds, comparisonKind, update, true);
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
    `${fmt(patches.length)} 组补丁对比　·　${fmt(current)} 个当前物品　·　${fmt(items.length - current)} 个仅历史物品　·　当前 Build ${build}`,
    `${fmt(patches.length)} patch comparisons · ${fmt(current)} current items · ${fmt(items.length - current)} historical-only items · Current build ${build}`,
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
  const selectors = 'details:not(.unchanged)';
  const open = Array.from(content.querySelectorAll(selectors), (node) => node.open);
  const unchanged = new Set(Array.from(content.querySelectorAll('.unchanged[open]'), (node) => node.closest('.appearance').dataset.index));
  translateUI();
  filter(false, true);
  renderHero();
  renderTab(attributeQuery);
  content.querySelectorAll(selectors).forEach((node, index) => {
    node.open = open[index];
    if (!node.matches('.appearance')) return;
    const expanded = unchanged.has(node.dataset.index);
    if (expanded || (node.open && !node.closest('.record:not([open])'))) fillAppearance(node);
    if (expanded) node.querySelector('.unchanged').open = true;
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
  if (button.dataset.sizeBuild) return queryFileSize(button);
  if (button.dataset.export) {
    const index = Number(button.dataset.export);
    return downloadReport(index, patchReport(index));
  }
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
