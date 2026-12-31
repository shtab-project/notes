import { tags, wikiLinks } from './links.js';
import { photoSource, readPhotos } from './photos.js';
import { isSearching, search } from './search.js';
import { NotesStore, inFolder, notePath, noteTitle, parentFolder, resolveNote } from './store.js';

const dayOf = (time) => new Date(time).toLocaleDateString('ru');
const momentOf = (time) => new Date(time).toLocaleString('ru', { dateStyle: 'medium', timeStyle: 'short' });
const byName = (left, right) => left.localeCompare(right, 'ru');
const same = (text) => text.normalize('NFC').toLocaleLowerCase('ru');
const noFilters = { q: '', folder: '', tag: '', from: '', to: '', sort: 'relevance', pages: 1 };

export default function notes(kit) {
  const { button, chips, choice, day, fold, form, go, heading, list, note: text, select } = kit;
  let userId = null;
  let stores = {};
  /** The note that the address asks for, once. */
  let wanted = null;
  let shown = null;
  /** Hits are out of date, the notes are not. */
  let onlySearch = false;
  let update = () => {};

  // ---- Changes. The store saves by itself, so the screen only has to show what is there ----

  /** Opens a note, and leaves what was set aside or searched as it is. */
  const openNote = (store, query, id, more) => {
    store.select(id);
    return go({ ...query, open: true, ...more });
  };
  const createNote = (store, query, folder = '', title = '', body = '') => {
    const { id } = store.create(title, folder, body);
    return openNote(store, query, id, { ...noFilters, reading: false });
  };
  const relocate = (store, { item, folder }, to) => {
    if (item) store.relocateNote(item, store.notes.find(({ id }) => id === item).title, to);
    else store.relocateFolder(folder, [to, folder.split('/').at(-1)].filter(Boolean).join('/'));
  };

  async function importNotes(store, query, files) {
    const texts = await Promise.all(files.map((file) => file.text()));
    files.forEach((file, index) =>
      store.create(file.name.replace(/\.(md|markdown)$/i, '').slice(0, 200), '', texts[index]));
    return openNote(store, query, store.activeId, noFilters);
  }

  /** A found note may be newer than what is here. */
  async function openFound(store, query, id, revision) {
    if (revision > store.revision && !store.hasUnsavedChanges) await store.load();
    if (!store.notes.some((note) => note.id === id))
      throw kit.refusal('Заметка недоступна. Обнови список, когда правки сохранятся.');
    return openNote(store, query, id);
  }

  /** A link to a missing note creates it. */
  function follow(store, query, target) {
    const { active } = store;
    const found = resolveNote(store.notes, target, active);
    if (found) return openNote(store, query, found.id);
    if (!store.editable) return undefined;
    const parts = target.replace(/\.md$/i, '').split('/').map((part) => part.trim()).filter(Boolean);
    const name = parts.pop();
    if (!name || name.length > 200) return undefined;
    const exact = target.includes('/');
    const folder = exact ? parts.join('/') : active.folder;
    const path = same(exact ? [folder, name].filter(Boolean).join('/') : name);
    // Several notes fit: let the user choose
    if (store.notes.some((note) => same(exact ? notePath(note) : noteTitle(note)) === path))
      return go({ ...query, ...noFilters, q: name, open: false });
    return createNote(store, query, folder, name);
  }

  // ---- Windows ----

  const folderForm = (store, query, parent, renamed) =>
    form(renamed ? 'Переименовать папку' : 'Новая папка', {
      values: { path: renamed?.split('/').at(-1) },
      submit: renamed ? 'Переименовать' : 'Создать папку',
      hint: parent && !renamed && `Внутри папки «${parent}».`,
      fields: [kit.text('path', renamed ? 'Название' : 'Путь папки', { required: true, max: 160, placeholder: 'Например, Проекты / Shtab' })],
      async save({ path }) {
        const parts = path.split('/').map((part) => part.trim()).filter(Boolean);
        if (!parts.length || (renamed && parts.length > 1) || parts.some((part) => /[\\[\]|]/.test(part) || /^\.{1,2}$/.test(part)))
          throw kit.refusal('Укажи имя папки. Вложенные папки разделяй символом /.');
        const next = [parent, ...parts].filter(Boolean).join('/');
        if (renamed) store.relocateFolder(renamed, next);
        else store.addFolder(next);
        return go(query);
      },
    });

  const moveForm = (store, query, what) => {
    const current = what.item ? store.notes.find(({ id }) => id === what.item).folder : parentFolder(what.folder);
    const folders = store.folderPaths().filter((folder) => what.item || !inFolder(folder, what.folder));
    return form('Переместить', {
      values: { to: current },
      submit: 'Переместить',
      fields: [select('to', 'Папка назначения', [['', 'Корень'], ...folders.map((folder) => [folder, folder])])],
      async save({ to }) {
        relocate(store, what, to);
        return go(query);
      },
    });
  };

  const removeForm = (store, query, { item, folder }) =>
    form(item ? 'Удалить заметку?' : 'Удалить папку?', {
      hint: item
        ? `«${noteTitle(store.notes.find(({ id }) => id === item))}». Восстановить её не получится.`
        : `«${folder}». Вложенные заметки и папки тоже удалятся.`,
      submit: item ? 'Удалить заметку' : 'Удалить папку',
      danger: true,
      fields: [],
      async save() {
        if (item) store.remove(item);
        else store.removeFolder(folder);
        return go({ ...query, open: false });
      },
    });

  const publishForm = (store, note) =>
    form('Опубликовать в общие?', {
      hint: `«${noteTitle(note)}» переместится в общие, и её увидят все пользователи Штаба.`,
      submit: 'Опубликовать',
      fields: [],
      async save() {
        if (!(await store.publish(note.id))) throw kit.refusal(store.warning);
        stores.shared.select(note.id);
        return go({ ...noFilters, scope: 'shared', open: true });
      },
    });

  // ---- The list aside ----

  const noteMenu = (store, query, note) => store.editable && [
    button(note.pinned ? 'Открепить' : 'Закрепить', () => {
      store.update(note.id, { pinned: !note.pinned });
      return go(query);
    }),
    store.scope === 'private' && store.canPublish && button('Опубликовать в общие…', () => publishForm(store, note)),
    button('Переместить…', () => moveForm(store, query, { item: note.id })),
    button('Скачать Markdown', () => download(note)),
    button('Удалить заметку', () => removeForm(store, query, { item: note.id }), { danger: true }),
  ];
  const download = (note) => kit.file(`${noteTitle(note).replace(/[<>:"/\\|?*]/g, '_')}.md`, note.body);
  const byline = (store, { author_name, published_at, created_at }) =>
    store.scope === 'shared' && author_name
      ? [author_name, `${published_at ? 'Опубликовано' : 'Создано'} ${momentOf(published_at ?? created_at)}`]
      : [];

  function tree(store, query) {
    const leaf = (note, path) => ({
      id: note.id,
      label: noteTitle(note),
      aside: dayOf(note.created_at),
      notes: [...byline(store, note), path && note.folder],
      pinned: note.pinned,
      current: note.id === store.activeId,
      open: () => openNote(store, query, note.id),
      menu: noteMenu(store, query, note) || undefined,
    });
    const sorted = store.notes.toSorted((left, right) => Date.parse(right.updated_at) - Date.parse(left.updated_at));
    const inside = (folder) => sorted.filter((note) => !note.pinned && note.folder === folder).map((note) => leaf(note));
    const paths = store.folderPaths();
    const branch = (parent) => paths.filter((path) => parentFolder(path) === parent).sort(byName).map((path) => ({
      path,
      label: path.split('/').at(-1),
      folders: branch(path),
      items: inside(path),
      add: store.editable && button('Новая заметка в папке', () => createNote(store, query, path), { icon: 'add' }),
      menu: store.editable ? [
        button('Новая заметка', () => createNote(store, query, path)),
        button('Новая папка', () => folderForm(store, query, path)),
        button('Переименовать', () => folderForm(store, query, parentFolder(path), path)),
        button('Переместить…', () => moveForm(store, query, { folder: path })),
        button('Удалить папку', () => removeForm(store, query, { folder: path }), { danger: true }),
      ] : undefined,
    }));
    return kit.tree(store.scope, {
      top: { label: 'Закреплённые', items: sorted.filter((note) => note.pinned).map((note) => leaf(note, true)) },
      folders: branch(''),
      items: inside(''),
      empty: 'Пока нет заметок.',
      move: store.editable && ((what, to) => {
        relocate(store, what, to);
        return go(query);
      }),
    });
  }

  function found(store, query, { hits, text: status, revision, more }) {
    const live = hits.filter(({ id }) => !store.savedNotes.has(id) || store.notes.some((note) => note.id === id));
    return [
      text(status),
      live.length > 0 && list(live.map((hit) => ({
        id: hit.id,
        title: noteTitle(hit),
        terms: hit.highlights,
        notes: [hit.folder, hit.snippet, dayOf(query.sort === 'created' ? hit.created_at : hit.updated_at)],
        current: hit.id === store.activeId,
        open: () => openFound(store, query, hit.id, revision),
      }))),
      more && button('Показать ещё', () => go({ ...query, pages: query.pages + 1 }), { quiet: true }),
    ];
  }

  function aside(store, query, results) {
    const set = (values) => go({ ...query, pages: 1, ...values });
    const allTags = [...new Set(store.notes.flatMap((note) => tags(note.body)))].sort(byName);
    const reset = () => go({ ...query, ...noFilters });
    const first = results?.hits[0];
    return [
      choice('Доступ к заметкам', [['private', 'Личные'], ['shared', 'Общие']], store.scope, (scope) =>
        go({ ...noFilters, scope, open: false })),
      store.editable && button('Новая заметка', () => createNote(store, query), { primary: true }),
      kit.search('Найти заметку', query.q, (q) => set({ q, open: false }), {
        enter: first && (() => openFound(store, query, first.id, results.revision)),
        clear: reset,
      }),
      fold('Фильтры и сортировка',
        choice('Папка', [['', 'Все папки'], ...store.folderPaths().map((path) => [path, path])], query.folder,
          (folder) => set({ folder }), { compact: true }),
        choice('Тег', [['', 'Все теги'], ...allTags.map((tag) => [tag, `#${tag}`])], query.tag,
          (tag) => set({ tag }), { compact: true }),
        day('С', query.from, (from) => set({ from }), { optional: true }),
        day('По', query.to, (to) => set({ to }), { optional: true }),
        choice('Сортировка', [
          ['relevance', 'По релевантности'], ['updated', 'Сначала изменённые'], ['created', 'Сначала созданные'],
        ], query.sort, (sort) => set({ sort }), { compact: true })),
      results && button('Сбросить поиск', reset, { quiet: true }),
      ...(results ? found(store, query, results) : [tree(store, query)]),
      allTags.length > 0 && chips('Теги', allTags.map((tag) => ({
        label: `#${tag}`,
        on: tag === query.tag,
        run: () => set({ tag: tag === query.tag ? '' : tag }),
      }))),
    ];
  }

  // ---- The open note ----

  function connections(store, query, note) {
    const incoming = store.notes.filter((other) => other.id !== note.id
      && wikiLinks(other.body).some((target) => resolveNote(store.notes, target, other)?.id === note.id));
    const outgoing = [...new Set(wikiLinks(note.body))];
    return kit.panel('Связи',
      heading(`Ссылаются на эту заметку: ${incoming.length}`),
      list(incoming.map((other) => ({
        id: other.id,
        title: noteTitle(other),
        notes: [other.folder],
        open: () => openNote(store, query, other.id),
      })), { empty: 'Пока никто.' }),
      heading(`Ссылки отсюда: ${outgoing.length}`),
      list(outgoing.map((target) => ({ id: target, title: target, open: () => follow(store, query, target) })),
        { empty: 'Добавь ссылку через [[название]].' }));
  }

  function editor(store, query, note) {
    const { editable } = store;
    const reading = !editable || Boolean(query.reading);
    return kit.editor(note.id, {
      title: note.title,
      text: note.body,
      editable,
      reading,
      placeholder: 'Начни писать. Введи [[, чтобы сослаться на заметку.',
      caption: byline(store, note).join('. '),
      tools: [
        editable && choice('Режим заметки', [[false, 'Редактор'], [true, 'Просмотр']], reading,
          (next) => go({ ...query, reading: next })),
        button('Связи заметки', () => go({ ...query, links: !query.links }), { icon: 'links', pressed: Boolean(query.links) }),
        kit.menu('Действия с заметкой', noteMenu(store, query, note) || [button('Скачать Markdown', () => download(note))]),
      ],
      extra: [query.links && connections(store, query, note)],
      rename(title) {
        store.relocateNote(note.id, title, note.folder);
        update();
      },
      change: (body) => store.update(note.id, { body }),
      save: () => store.save(),
      suggest: (typed) => store.notes
        .filter((other) => other.title.trim() && !/[[\]|\n]/.test(notePath(other)) && same(notePath(other)).includes(same(typed)))
        .slice(0, 7).map(notePath),
      known: (target) => Boolean(resolveNote(store.notes, target, note)),
      follow: (target) => follow(store, query, target),
      tag: (tag) => go({ ...query, ...noFilters, tag, open: false }),
      photo: (id) => photoSource(store, note.id, id),
      attach: editable && ((files) => readPhotos(kit, store, note.id, files)),
    });
  }

  // ---- The screen ----

  async function open(signal) {
    const { user } = await kit.request('GET', '/api/me', { signal });
    if (user.id === userId) return;
    userId = user.id;
    const create = (scope) => new NotesStore(kit, userId, scope, () => update(scope));
    stores = { private: create('private'), shared: create('shared') };
  }

  const page = {
    start() {
      const params = new URLSearchParams(location.search);
      wanted = params.get('note');
      shown = null;
      return { ...noFilters, scope: params.get('scope') === 'shared' ? 'shared' : 'private', open: Boolean(wanted) };
    },
    async load(signal, query) {
      if (!shown) await open(signal);
      const store = stores[query.scope];
      if (!shown || shown.scope !== query.scope || (shown === query && !onlySearch)) await store.load();
      onlySearch = false;
      if (wanted) {
        if (store.notes.some(({ id }) => id === wanted)) store.select(wanted);
        else {
          store.activeId = null;
          store.warning = 'Заметка не найдена или недоступна.';
        }
        wanted = null;
      }
      const results = isSearching(query) ? await search(kit, store, query, signal) : null;
      shown = query;
      return { store, results };
    },
    watch(redraw, reload) {
      update = (scope) => {
        if (scope && scope !== shown?.scope) return;
        if (!shown || !isSearching(shown)) return redraw();
        onlySearch = true;
        reload();
      };
      return () => { update = () => {}; };
    },
    unsaved: () => Object.values(stores).some((store) => store.hasUnsavedChanges),
    view({ store, results }, query) {
      const { active, editable, warning } = store;
      return kit.desk('Заметки', {
        open: query.open,
        back: button('К списку', () => go({ ...query, open: false }), { quiet: true }),
        tools: editable && [
          button('Новая папка', () => folderForm(store, query, ''), { icon: 'folder' }),
          kit.upload('Импорт Markdown', '.md,.markdown,text/markdown', (files) => importNotes(store, query, files), { icon: 'import' }),
        ],
        problem: warning,
        side: aside(store, query, results),
        main: [
          active
            ? editor(store, query, active)
            : kit.message('Выбери заметку', [
                editable && button('Создать заметку', () => createNote(store, query), { primary: true }),
              ]),
        ],
      });
    },
  };

  return { 'shtab-notes': page };
}
