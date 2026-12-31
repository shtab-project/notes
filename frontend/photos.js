/** Photos wait in the store until the note that shows them is saved. */
const types = ['image/jpeg', 'image/png', 'image/webp', 'image/gif'];

export const photoSource = (store, noteId, id) =>
  store.uploads.get(id)?.url ?? `/api/plugins/notes/${noteId}/images/${id}`;

const readUrl = (file) => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(reader.result);
  reader.onerror = () => reject(reader.error);
  reader.readAsDataURL(file);
});

export async function readPhotos(kit, store, noteId, files) {
  if (files.length + store.uploads.size > 10) throw kit.refusal('Добавляй до 10 фото за один раз.');
  const uploads = [];
  for (const file of files) {
    if (!types.includes(file.type)) throw kit.refusal('Выбери изображение PNG, JPEG, WebP или GIF.');
    if (file.size > 10 * 1024 * 1024) throw kit.refusal('Одно фото может весить до 10 МБ.');
    const bitmap = await createImageBitmap(file);
    const pixels = bitmap.width * bitmap.height;
    bitmap.close();
    if (pixels > 32_000_000) throw kit.refusal('Выбери фото до 32 мегапикселей.');
    uploads.push({ id: crypto.randomUUID(), note_id: noteId, url: await readUrl(file) });
  }
  for (const item of uploads) store.uploads.set(item.id, item);
  return uploads.map(({ id }) => id);
}
