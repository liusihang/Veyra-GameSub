(() => {
  'use strict';
  const catalog = window.POLICE_PREVIEWS;
  const frames = catalog.previews;
  const $ = id => document.getElementById(id);
  for (const group of ['ui','scene']) {
    document.querySelector(`[data-group="${group}"] span`).textContent = frames.filter(f => f.group === group).length;
  }
  const density = {full:'基准画面',compact:'缩小画面',minimal:'更小画面'};
  const initial = frames.find(f => f.id === location.hash.slice(1));
  const state = {group:initial?.group || 'ui',density:'all',search:'',selected:initial?.id || 'ui-01',reference:null,zoom:'fit',background:'dark'};
  let visible = [];

  function pressed(selector,property) {
    document.querySelectorAll(selector).forEach(button => button.setAttribute('aria-pressed',String(button.dataset[property] === state[property === 'bg' ? 'background' : property])));
  }
  function selectFrame(id, focusList = false) {
    state.selected = id;
    history.replaceState(null,'','#'+id);
    renderList(); renderFrame();
    if (focusList) document.querySelector(`[data-frame="${id}"]`)?.focus({preventScroll:true});
  }
  function filter() {
    const query = state.search.trim().toLowerCase();
    visible = frames.filter(f => (state.group === 'all' || f.group === state.group)
      && (state.density === 'all' || f.density === state.density)
      && (!query || (f.title+' '+f.description+' '+(f.caption || '')+' '+f.people.join(' ')).toLowerCase().includes(query)));
    $('preview-count').textContent = visible.length+' 张';
    $('empty-state').hidden = visible.length > 0;
    pressed('[data-group]','group'); pressed('[data-density]','density');
    if (visible.length && !visible.some(f => f.id === state.selected)) {
      state.selected = visible[0].id;
      history.replaceState(null,'','#'+state.selected);
    }
    renderList(); renderFrame();
  }
  function renderList() {
    const fragment = document.createDocumentFragment();
    for (const frame of visible) {
      const button = document.createElement('button');
      button.className = 'scene'; button.dataset.frame = frame.id;
      button.setAttribute('aria-current',String(frame.id === state.selected));
      const number = document.createElement('span'); number.className = 'scene-number'; number.textContent = String(frame.number).padStart(2,'0');
      const label = document.createElement('span'); label.className = 'scene-label';
      const title = document.createElement('span'); title.className = 'scene-title'; title.textContent = frame.title;
      const meta = document.createElement('span'); meta.className = 'scene-meta';
      meta.textContent = density[frame.density]+' · '+(frame.group === 'ui' ? '透明 UI' : '场景验证');
      label.append(title,meta); button.append(number,label);
      button.addEventListener('click',() => selectFrame(frame.id)); fragment.append(button);
    }
    $('scene-list').replaceChildren(fragment);
  }
  function setImage(img,frame) {
    img.src = frame.image+(location.protocol==='file:' ? '' : '?v='+catalog.revision); img.alt = frame.title+'。'+frame.description;
    img.dataset.naturalWidth = String(frame.width);
    img.style.width = state.zoom === 'fit' ? '' : Math.round(frame.width*Number(state.zoom))+'px';
  }
  function renderFrame() {
    const frame = frames.find(f => f.id === state.selected);
    const index = visible.findIndex(f => f.id === state.selected);
    $('frame-kind').textContent = frame.group === 'ui' ? '仅警用 UI' : '画面共存验证';
    $('frame-title').textContent = frame.title;
    $('frame-description').textContent = frame.description;
    $('frame-index').textContent = visible.length ? (index+1)+' / '+visible.length : '0 / 0';
    $('previous').disabled = index <= 0; $('next').disabled = index < 0 || index >= visible.length-1;
    $('image-size').textContent = frame.width+' × '+frame.height;
    setImage($('preview-image'),frame);
    $('open-image').href = frame.image;
    $('density-note').textContent = density[frame.density];
    const role = frame.speakerRole==='dispatcher' ? '中央调度 · ' : frame.speakerRole==='officer' ? '警员 · ' : '';
    $('caption-note').textContent = role+'随画面缩放 '+Math.round(frame.hudScale*100)+'% · '+(frame.pages > 1 ? `同一句长译文 · 第 ${frame.page} / ${frame.pages} 页 · 每页两行`
      : frame.group === 'ui' ? '透明底图，可切换背景检查文字与边缘。' : '含视频背景与其他字幕，用于检查共存与遮挡。');
    const checks = frame.alignment ? Object.values(frame.alignment) : [];
    $('verification-summary').textContent = checks.length ? '对齐差值 '+Math.max(...checks)+' px' : '边界与显示检查已通过';
    $('verification-detail').textContent = checks.length
      ? `本帧检查了 ${checks.length} 项边界、文字对齐、短划线或内边距，对应最大差值为 ${Math.max(...checks)} 个逻辑像素。`
      : '该场景已通过视频矩形边界、原生字幕保留区和状态显示回归检查。';
    $('source-caption').hidden = !frame.caption;
    $('source-caption').textContent = frame.caption ? '完整演示译文：'+frame.caption : '';
    $('reference-pane').hidden = !state.reference;
    $('canvases').classList.toggle('comparing',!!state.reference);
    $('compare').textContent = state.reference ? '重新固定当前图' : '固定为对照';
    $('compare').setAttribute('aria-pressed',String(!!state.reference));
    if (state.reference) {
      const reference = frames.find(f => f.id === state.reference);
      $('reference-title').textContent = '对照 · '+reference.title;
      setImage($('reference-image'),reference);
    }
  }
  function step(direction) {
    const index = visible.findIndex(f => f.id === state.selected);
    const next = visible[index+direction];
    if (next) selectFrame(next.id);
  }
  document.querySelectorAll('[data-group]').forEach(button => button.addEventListener('click',() => {state.group = button.dataset.group;filter();}));
  document.querySelectorAll('[data-density]').forEach(button => button.addEventListener('click',() => {state.density = button.dataset.density;filter();}));
  document.querySelectorAll('[data-bg]').forEach(button => button.addEventListener('click',() => {
    state.background = button.dataset.bg; $('canvases').dataset.background = state.background; pressed('[data-bg]','bg');
  }));
  $('search').addEventListener('input',event => {state.search = event.target.value;filter();});
  $('zoom').addEventListener('change',event => {state.zoom = event.target.value;$('canvases').dataset.zoom = state.zoom;renderFrame();});
  $('previous').addEventListener('click',() => step(-1)); $('next').addEventListener('click',() => step(1));
  $('compare').addEventListener('click',() => {state.reference = state.selected;renderFrame();});
  $('close-compare').addEventListener('click',() => {state.reference = null;renderFrame();});
  window.addEventListener('keydown',event => {
    if (/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName) || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {event.preventDefault();step(event.key === 'ArrowLeft' ? -1 : 1);}
  });
  window.addEventListener('hashchange',() => {
    const frame = frames.find(f => f.id === location.hash.slice(1));
    if (!frame) return;
    state.group = frame.group; state.density = 'all'; state.search = ''; state.selected = frame.id;
    $('search').value = '';
    filter();
  });
  $('render-date').textContent = catalog.date;
  $('review-stats').textContent = `随游戏画面等比缩放 · ${frames.length} 张预览 · ${catalog.validation.alignmentChecks} 项对齐检查`;
  filter();
})();
