/** Search on the server, with the notes that are not saved yet looked through here. */
import { tags } from './links.js';
import { inFolder } from './store.js';

const PAGE = 30;
const photo = /!\[Фото\]\(photo:[\da-f-]{36}\)/g;

export const isSearching = ({ q, folder, tag, from, to, sort }) =>
  Boolean(q?.trim() || folder || tag || from || to || sort !== 'relevance');

function findLocally(notes, { q, folder, tag, from, to, sort }) {
  const terms = [...q.matchAll(/"([^"]+)"|([^"\s]+)/g)].map((match) => (match[1] || match[2]).toLowerCase());
  const key = sort === 'created' ? 'created_at' : 'updated_at';
  return notes
    .map((note) => ({ note, day: note[key].slice(0, 10), body: note.body.replace(photo, ' ') }))
    .filter(({ note, day, body }) =>
      !(from && day < from) && !(to && day > to)
      && (!folder || inFolder(note.folder, folder))
      && (!tag || tags(note.body).includes(tag))
      && terms.every((term) => `${note.title}\n${note.folder}\n${body}`.toLowerCase().includes(term)))
    .map(({ note, body }) => {
      const start = Math.max(0, body.toLowerCase().indexOf(terms[0] ?? '') - 65);
      return { ...note, snippet: (start ? '…' : '') + body.slice(start, start + 190), highlights: terms };
    })
    .sort((left, right) => right[key].localeCompare(left[key]));
}

export async function search(kit, store, query, signal) {
  const { q, folder, tag, from, to, sort, pages } = query;
  if (from && to && from > to) return { hits: [], text: 'Начало периода позже окончания.' };
  const filters = Object.entries({ query: q.trim(), folder, tags: tag, date_from: from, date_to: to, sort });
  const params = new URLSearchParams(filters.filter(([, value]) => value));
  try {
    const items = [];
    let answer;
    do {
      answer = await kit.request('GET',
        `/api/plugins/notes/search?visibility=${store.scope}&limit=${PAGE}&offset=${items.length}&${params}`, { signal });
      items.push(...answer.items);
    } while (answer.items.length && items.length < Math.min(answer.total, pages * PAGE));

    const drafts = store.notes.filter((note) => store.savedNotes.get(note.id) !== JSON.stringify(note));
    const live = new Set(store.notes.map(({ id }) => id));
    const saved = items.filter(({ id }) =>
      !drafts.some((note) => note.id === id) && (live.has(id) || !store.savedNotes.has(id)));
    const hits = [...findLocally(drafts, query), ...saved];
    const total = answer.total + hits.length - items.length;
    return {
      hits,
      revision: answer.revision,
      more: items.length < answer.total,
      text: (total ? `Найдено: ${total}` : 'Ничего не найдено') + (drafts.length ? '. С учётом черновиков' : ''),
    };
  } catch (error) {
    if (signal.aborted) throw error;
    if ([401, 403].includes(error.status)) return { hits: [], text: 'Нет доступа к заметкам. Войди в Штаб ещё раз.' };
    const hits = findLocally(store.notes, query);
    return { hits, text: `${hits.length ? `Найдено: ${hits.length}` : 'Ничего не найдено'}. Сервер не ответил, это поиск по точному совпадению.` };
  }
}
