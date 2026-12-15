'use strict';
const $ = (id) => document.getElementById(id);
const { items, groups, categories, patches, labels, resources, cached, current, build, pathBuild } = window.archive;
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
const partSize = 500,
  pageSize = 60;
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
let selected, detail, events, a, b, related, historyKind;
let results = items,
  page = 0;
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

function filter() {
  const term = $('query').value.trim().toLowerCase(),
    category = $('category').value,
    mode = $('filter').value;
  results = items.filter(
    (item) =>
      (!category || String(item[3]) === category) &&
      (!term || search.get(item[0]).includes(term)) &&
      (!mode ||
        (mode === 'history' && item[6]) ||
        (mode === 'icons' && item[7]) ||
        (mode === 'gone' && item[3] === -1)),
  );
  if (/^\d+$/.test(term)) results.sort((left, right) => Number(right[0] == term) - Number(left[0] == term));
  page = 0;
  list();
}

function list(focus = false) {
  const total = Math.ceil(results.length / pageSize);
  $('count').textContent = fmt(results.length) + ' 件物品';
  $('page').textContent = (total ? page + 1 : 0) + ' / ' + fmt(total);
  $('prev').disabled = page <= 0;
  $('next').disabled = page + 1 >= total;
  $('list').innerHTML =
    results
      .slice(page * pageSize, (page + 1) * pageSize)
      .map(
        (item) =>
          `<button data-id="${item[0]}" class="item ${item === selected ? 'chosen' : ''}">${thumb(item)}<span><b>${itemName(item)}</b><small>${escapeText(item[1] ? item[2] : groups[item[4]])}</small></span><code>${item[0]}</code></button>`,
      )
      .join('') || '<p class="empty">未找到匹配物品</p>';
  $('list').scrollTop = 0;
  if (focus) $('list').querySelector('.chosen')?.scrollIntoView({ block: 'center' });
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
  selected = item;
  document
    .querySelectorAll('.item')
    .forEach((button) => button.classList.toggle('chosen', +button.dataset.id === id));
  $('layout').classList.add('detail');
  $('hero').innerHTML = `<button class="back" id="back">← 目录</button>${thumb(item)}
    <div class="title"><div class="crumb">${escapeText(categories[item[3]])}　/　${escapeText(groups[item[4]])}</div>
    <h2>${itemName(item)}</h2><span>${escapeText(item[1] ? item[2] : '')} <code>Type ID ${id}</code></span></div>
    <div class="summary"><span>直接变更版本</span><strong>${item[6]}</strong></div>`;
  $('back').onclick = () => $('layout').classList.remove('detail');
  $('content').textContent = '加载物品资料…';
  detail = null;
  try {
    const data = await loadPart(id);
    if (selected !== item) return;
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
    related = false;
    historyKind = $('filter').value === 'icons' ? 'icon' : 'all';
    show(tab);
  } catch (error) {
    if (selected === item) $('content').textContent = error.message;
  }
}

function show(tab, reset = true) {
  if (!detail) return;
  document
    .querySelectorAll('nav button')
    .forEach((button) => button.classList.toggle('active', button.dataset.tab === tab));
  if (reset) $('content').scrollTop = 0;
  if (tab === 'info') info();
  if (tab === 'history') historyView();
  if (tab === 'compare') compare();
  const url = '#' + selected[0] + '/' + tab + (tab === 'compare' ? '/' + a + '/' + b : '');
  if (location.hash !== url) history.replaceState(null, '', url);
}

function info() {
  const [description, properties, attributes, direct] = detail;
  const last = direct.at(-1);
  const values = Object.entries(properties)
    .map(
      ([key, value]) =>
        `<div><dt>${fields[key]}</dt><dd>${typeof value === 'boolean' ? (value ? '是' : '否') : fmt(value)}</dd></div>`,
    )
    .join('');
  $('content').innerHTML =
    `<div class="sectionHead"><h3>物品描述</h3><code>${selected[3] === -1 ? '仅历史收录' : 'Build ' + build}</code></div>
    <div class="desc">${escapeText(description) || (selected[3] === -1 ? '当前静态数据未收录此物品，可查看历史变更。' : '当前静态数据未提供描述。')}</div>
    ${last ? `<button class="recent" data-tab="history">最近直接变更　${day(last[0])}　·　Build ${version(last[0])} <span>查看历史 →</span></button>` : ''}
    ${values ? `<h3>基础信息</h3><dl>${values}</dl>` : ''}
    ${
      attributes.length
        ? `<div class="sectionHead"><h3>Dogma 属性 · ${attributes.length}</h3><input type="search" id="attribute" placeholder="查找属性或 ID"></div>
    <p class="muted">按游戏内部原始数值显示，未换算百分比或时间单位。</p>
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

function source(index, cid = '', text = '原文 ↗') {
  const url = origin + patches[index][3] + '.html' + (/^cid-\d+$/.test(cid) ? '#' + cid : '');
  return `<a href="${url}" rel="noopener" target="_blank">${text}</a>`;
}
function isIcon(kind) {
  return kind === '图标' || kind === '图标文件';
}
function isFile(kind) {
  return ['模型', '贴图', '图标文件'].includes(kind);
}
function valueCell(value, kind, field) {
  if (value === '') return '<span class="muted">' + (isFile(kind) ? '此前未记录' : '未记录') + '</span>';
  if (hashKey.test(value)) {
    const md5 = value.split('_')[1];
    const image = cached.includes(value) ? 'icons/' + md5 + '.png' : remote + value;
    const icon = isIcon(kind)
      ? `<div class="historic"><img alt="历史图标" loading="lazy" src="${image}"><small hidden>原图不可用</small></div>`
      : '';
    return (
      icon +
      `<a class="hash" href="${remote + value}" target="_blank" rel="noopener" title="${value}">${md5} ↗</a>`
    );
  }
  const text = escapeText(value);
  if (text.length > 350)
    return `<details><summary>${field === '描述' ? '展开描述' : '展开全文'}</summary>${text}</details>`;
  return text;
}

function row([index, kind, field, old, next, cid, warning]) {
  const file = isFile(kind);
  const title = file ? field.split('/').at(-1) : fields[field] || translations.get(field) || field;
  return `<div class="diffRow">
    <div class="field"><small>${kind}${file ? ' · 路径关联' : ''}</small><b>${escapeText(title)}</b>
    ${title !== field ? `<small>${escapeText(field)}</small>` : ''}
    ${warning ? '<small class="warning">中间记录不连续</small>' : ''}${source(index, cid)}</div>
    <div class="val">${valueCell(old, kind, field)}</div><div class="val new">${valueCell(next, kind, field)}</div></div>`;
}
const association =
  '<p class="muted note">文件按 Build ' + pathBuild + ' 的默认外观路径关联，旧版实际引用可能不同。哈希为归档记录的 MD5。</p>';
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
      <div class="origin">${patches[index][1]} → ${version(index)}　${patches[index][0].slice(11)} UTC　${source(index)}
      <button data-patch="${index}">对比此版本 →</button></div>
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
    ${historyKind === 'direct' ? '' : association}${blocks || '<p class="empty">Hoboleaks 未收录此范围的变更。</p>'}`;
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

function selector(id, index, indices) {
  return `<select id="${id}" aria-label="版本 ${id}">${indices
    .map((number) => {
      const time = number < 0 ? '时间未知' : patches[number][0].slice(0, 16).replace('T', ' ');
      return `<option value="${number}" ${number === index ? 'selected' : ''}>${version(number)}　·　${time}</option>`;
    })
    .join('')}</select>`;
}

function compare() {
  const indices = related
    ? [...new Set([a, b, latest, ...events.flatMap((entry) => [entry[0], entry[0] - 1])])].sort(
        (x, y) => y - x,
      )
    : Array.from({ length: latest + 2 }, (_, offset) => latest - offset);
  const rows = netChanges(a, b, events);
  const restored = rows.filter((entry) => entry[3] === entry[4] && !entry[6]);
  const net = rows.filter((entry) => entry[3] !== entry[4] || entry[6]);
  const direct = net.filter((entry) => !isFile(entry[1]));
  const linked = net.filter((entry) => isFile(entry[1]));
  const days = Math.abs(Date.parse(day(a)) - Date.parse(day(b))) / 86400000;
  const gap = gaps.find((index) => index > Math.min(a, b) && index <= Math.max(a, b));
  const total = direct.length + linked.length;
  const missing =
    gap === undefined
      ? ''
      : `<p class="warning">归档从 ${version(gap - 1)} 到 ${patches[gap][1]} 缺少衔接记录。下方仅汇总已知变更。</p>`;
  $('content').innerHTML = `<div class="sectionHead"><h3>选择版本 <small>UTC</small></h3>
    <label><input type="checkbox" id="related" ${related ? 'checked' : ''}> 仅相关版本及前一版</label></div>
    <div class="picker">${selector('a', a, indices)}<button id="swap" title="交换版本" aria-label="交换版本">⇄</button>${selector('b', b, indices)}</div>
    <div class="range">${Number.isFinite(days) ? '相隔 ' + fmt(days) + ' 天　·　' : ''}直接变更 ${direct.length} 项　·　关联文件 ${linked.length} 项${restored.length ? '　·　区间内恢复原值 ' + restored.length + ' 项' : ''}</div>
    ${missing}${linked.length ? association : ''}
    ${
      a === b
        ? '<p class="empty">请选择两个不同的版本。</p>'
        : total
          ? `<div class="diffRow headings"><span>变更项</span><span>Build ${version(a)}</span><span>Build ${version(b)}</span></div>
    ${net.map(row).join('')}`
          : '<p class="empty">所选区间未发现可确认的净变化。归档可能不完整。</p>'
    }
    ${restored.length ? `<details class="record"><summary>已恢复原值的字段（${restored.length}）</summary>${restored.map(row).join('')}</details>` : ''}
    <p class="muted note">按区间内首次旧值和末次新值汇总。点击原文可核对末次记录。未出现的字段不代表已确认相同。</p>`;
  $('a').onchange = (event) => {
    a = +event.target.value;
    show('compare');
  };
  $('b').onchange = (event) => {
    b = +event.target.value;
    show('compare');
  };
  $('swap').onclick = () => {
    [a, b] = [b, a];
    show('compare');
  };
  $('related').onchange = (event) => {
    related = event.target.checked;
    compare();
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
  build + '　·　外观路径 Build ' + pathBuild;
$('category').insertAdjacentHTML(
  'beforeend',
  Object.entries(categories)
    .filter(([id]) => +id >= 0)
    .sort((left, right) => left[1].localeCompare(right[1], 'zh'))
    .map(([id, title]) => `<option value="${id}">${escapeText(title)}</option>`)
    .join(''),
);
$('query').oninput = filter;
$('query').onkeydown = (event) => {
  if (event.key === 'Enter' && !event.isComposing && results.length) openItem(results[0][0]);
};
$('filter').onchange = $('category').onchange = filter;
$('prev').onclick = () => {
  page--;
  list();
};
$('next').onclick = () => {
  page++;
  list();
};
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
  if (button.dataset.id) openItem(+button.dataset.id);
  if (button.dataset.tab) show(button.dataset.tab);
  if (button.dataset.patch) {
    b = +button.dataset.patch;
    a = b - 1;
    show('compare');
  }
});
const [entry, tab, start, end] = location.hash.slice(1).split('/');
const initial = entry && dictionary.has(+entry) ? +entry : dictionary.has(23911) ? 23911 : items[0][0];
const valid = (value) => (/^(-1|\d+)$/.test(value) && +value <= latest ? +value : undefined);
page = Math.floor(items.indexOf(dictionary.get(initial)) / pageSize);
openItem(initial, ['history', 'compare'].includes(tab) ? tab : 'info', valid(start), valid(end));
list(true);
if (!entry && matchMedia('(max-width: 760px)').matches) $('layout').classList.remove('detail');
