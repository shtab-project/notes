import { escape, tags } from './markdown.js';

export const searchControls = `
  <details class="search-options">
    <summary>Фильтры и сортировка</summary>
    <div>
      <label>Папка<select name="folder"></select></label>
      <label>Тег<select name="tags"></select></label>
      <label>С<input type="date" name="date_from"></label>
      <label>По<input type="date" name="date_to"></label>
      <label>Сортировка<select name="sort">
        <option value="relevance">По релевантности</option>
        <option value="updated">Сначала изменённые</option>
        <option value="created">Сначала созданные</option>
      </select></label>
      <button type="button" class="text-button" data-action="reset">Сбросить</button>
    </div>
  </details>
  <div class="search-status" role="status" hidden></div>`;

function highlight(value, terms) {
  const clean = [...new Set(terms.filter(Boolean))].sort((a, b) => b.length - a.length);
  if (!clean.length) return escape(value);
  const pattern = new RegExp(clean.map(term => term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|'), 'giu');
  let offset = 0, result = '';
  for (const match of value.matchAll(pattern)) {
    result += escape(value.slice(offset, match.index)) + '<mark>' + escape(match[0]) + '</mark>';
    offset = match.index + match[0].length;
  }
  return result + escape(value.slice(offset));
}

function localResults(notes, params) {
  const terms = [...params.get('query').matchAll(/"([^"]+)"|([^"\s]+)/g)].map(m => (m[1] || m[2]).toLowerCase());
  const folder = params.get('folder');
  const tag = params.get('tags');
  const results = [];
  for (const note of notes) {
    const day = note[params.get('sort') === 'created' ? 'created_at' : 'updated_at'].slice(0, 10);
    if ((params.get('date_from') && day < params.get('date_from')) || (params.get('date_to') && day > params.get('date_to'))) continue;
    if (folder && note.folder !== folder && !note.folder.startsWith(folder + '/')) continue;
    if (tag && !tags(note.body).includes(tag)) continue;
    const body = note.body.replace(/!\[Фото\]\(photo:[\da-f-]{36}\)/g, ' ');
    const source = [note.title, note.folder, body].join('\n').toLowerCase();
    if (!terms.every(term => source.includes(term))) continue;
    const start = Math.max(0, body.toLowerCase().indexOf(terms[0] || '') - 65);
    results.push({ ...note, snippet: (start ? '…' : '') + body.slice(start, start + 190), highlights: terms });
  }
  const key = params.get('sort') === 'created' ? 'created_at' : 'updated_at';
  return results.sort((a,b) => b[key].localeCompare(a[key]));
}

export class SidebarSearch {
  constructor(editor, signal) {
    this.editor = editor;
    const root = editor.shadowRoot;
    this.list = root.querySelector('.note-list');
    this.field = root.querySelector('.search input');
    this.options = root.querySelector('.search-options');
    this.status = root.querySelector('.search-status');
    this.controls = Object.fromEntries([...this.options.querySelectorAll('[name]')].map(e => [e.name, e]));
    this.options.addEventListener('change', event => {
      if (event.target.name === 'tags') editor.tag = event.target.value;
      editor.renderList();
    }, {signal});
    window.addEventListener('keydown', event => this.key(event), { signal });
    signal.addEventListener('abort', () => this.cancel(), {once:true});
  }

  cancel() {
    clearTimeout(this.timer);
    this.request?.abort();
  }

  reset() {
    this.cancel();
    this.editor.query = this.editor.tag = this.field.value = '';
    for (const input of Object.values(this.controls)) input.value = input.name === 'sort' ? 'relevance' : '';
    this.options.open = false;
  }

  key(event) {
    const root = this.editor.shadowRoot;
    if (root.querySelector('dialog[open]') || event.isComposing) return;
    if ((event.metaKey || event.ctrlKey) && event.code === 'KeyK') {
      event.preventDefault();
      this.editor.mobileEditor = false;
      root.querySelector('.notes-layout').classList.remove('editing');
      this.field.focus();
      this.field.select();
      return;
    }
    const active = root.activeElement;
    if (!active || !(active === this.field || this.list.contains(active) || this.options.contains(active))) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      this.reset();
      this.editor.renderList();
      this.field.focus();
      return;
    }
    if (this.status.hidden || this.options.contains(active)) return;
    const buttons = [...this.list.querySelectorAll('.note-item')];
    if (!buttons.length) return;
    if (event.key === 'Enter' && active === this.field) {
      event.preventDefault();
      buttons[0].click();
    }
    if (['ArrowDown', 'ArrowUp'].includes(event.key)) {
      event.preventDefault();
      const position = buttons.indexOf(active);
      const next = event.key === 'ArrowDown' ? Math.min(position + 1, buttons.length - 1) : position - 1;
      (buttons[next] || this.field).focus();
    }
  }

  render(allTags) {
    this.cancel();
    const {store, query, tag} = this.editor;
    const {folder, tags: tagSelect, sort, date_from, date_to} = this.controls;
    const choices = (field, values, label, selected) => {
      const html = '<option value="">' + label + '</option>' + values.map(value =>
        `<option value="${escape(value)}">${escape(value)}</option>`).join('');
      if (field.dataset.scope !== store.scope || field.innerHTML !== html) {
        field.innerHTML = html;
        field.dataset.scope = store.scope;
        field.value = values.includes(selected) ? selected : '';
      }
    };
    choices(folder, store.folderPaths(), 'Все папки', folder.value);
    choices(tagSelect, allTags, 'Все теги', tag);
    tagSelect.value = tag;
    const params = new URLSearchParams({visibility:store.scope, query:query.trim(),sort:sort.value,limit: '30'});
    for (const control of [folder,date_from,date_to]) if (control.value) params.set(control.name,control.value);
    if (tag) params.append('tags', tag);
    const enabled = Boolean(query.trim() || folder.value || date_from.value || date_to.value || tag || sort.value !== 'relevance');
    this.status.hidden = !enabled;
    this.editor.shadowRoot.querySelector('.explorer-heading').hidden = enabled;
    if (!enabled) return false;
    this.list.replaceChildren();
    if (date_to.value && date_from.value > date_to.value) {
      this.status.textContent = 'Начало периода позже окончания.';
      return true;
    }
    this.status.textContent = 'Ищем…';
    this.request = new AbortController();
    const {signal} = this.request;
    this.timer = setTimeout(() => this.fetchPage(store, params, signal, []), 250);
    return true;
  }

  async fetchPage(store, params, signal, previous) {
    try {
      const response = await fetch('/api/plugins/notes/search?' + params, { signal, cache: 'no-store' });
      if (signal.aborted || this.editor.store !== store) return;
      if (response.status === 401 || response.status === 403) {
        this.list.replaceChildren();
        this.status.textContent = 'Нет доступа к заметкам. Проверьте авторизацию.';
        return;
      }
      if (!response.ok) throw new Error();
      const result = await response.json();
      if (signal.aborted || this.editor.store !== store) return;
      const changed = store.notes.filter(note => store.savedNotes.get(note.id) !== JSON.stringify(note));
      const dirty = new Set(changed.map(n => n.id));
      const items = [...previous, ...result.items];
      const live = new Set(store.notes.map(note => note.id));
      const saved = items.filter(item => !dirty.has(item.id) && (!store.savedNotes.has(item.id) || live.has(item.id)));
      const hits = [...localResults(changed,params), ...saved];
      this.draw(hits, result.total + hits.length - items.length, changed.length ? 'С учётом черновиков' : '');
      this.revision = result.revision;
      if (items.length < result.total) {
        const more = document.createElement('button');
        more.className = 'text-button';
        more.textContent = 'Показать ещё';
        more.onclick = () => {
          more.disabled = true;
          params.set('offset', String(items.length));
          this.fetchPage(store,params,signal,items);
        };
        this.list.append(more);
      }
    } catch {
      if (signal.aborted) return;
      const hits = localResults(store.notes,params);
      this.draw(hits,hits.length,'Локальный поиск по точному совпадению');
    }
  }

  draw(hits, count, message) {
    this.status.textContent = (count ? 'Найдено: ' + count : 'Ничего не найдено') + (message ? ' · ' + message : '');
    this.list.innerHTML = hits.map(hit => {
      const mark = value => highlight(value,hit.highlights);
      const timestamp = this.controls.sort.value === 'created' ? hit.created_at : hit.updated_at;
      return `<button class="note-item search-hit${hit.id === this.editor.store.activeId ? ' selected' : ''}" data-action="select" data-id="${escape(hit.id)}">
        <strong>${mark(hit.title || 'Без названия')}</strong>
        ${hit.folder ? `<small>${mark(hit.folder)}</small>` : ''}
        <span class="item-preview">${mark(hit.snippet)}</span>
        <time datetime="${escape(timestamp)}">${new Date(timestamp).toLocaleDateString('ru')}</time>
      </button>`;
    }).join('') + '<div class="root-drop" data-drop-folder="" hidden></div>';
  }
}
