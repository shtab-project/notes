import { createId } from './store.js';

export const photoLine = /^!\[Фото\]\(photo:([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})\)$/;
const marker = (id) => `\n![Фото](photo:${id})\n`;

export function photoSource(store, id) {
  const upload = store.uploads.get(id);
  if (upload?.note_id === store.activeId) return upload.url;
  return `/api/plugins/notes/${store.activeId}/images/${id}`;
}

export function editorText(area) {
  return [...area.querySelectorAll('.note-body, figure')].map((block) =>
    block.dataset.photo ? marker(block.dataset.photo) : block.value
  ).join('');
}

function textBlock(text, placeholder) {
  const field = document.createElement('textarea');
  field.className = 'note-body';
  field.rows = 1;
  field.setAttribute('aria-label', 'Текст заметки');
  if (placeholder) field.placeholder = 'Начните писать. Введите [[, чтобы сослаться на заметку.';
  field.value = text;
  return field;
}

export function renderBlocks(area, store, trashIcon) {
  const blocks = store.active.body.split(new RegExp('\\n' + photoLine.source.slice(1, -1) + '\\n'));
  const suggestions = area.querySelector('.link-suggestions');
  suggestions.hidden = true;
  area.replaceChildren();
  blocks.forEach((value, index) => {
    if (index % 2 === 0) {
      area.append(textBlock(value, blocks.length === 1));
      return;
    }
    const figure = document.createElement('figure');
    figure.dataset.photo = value;
    const image = new Image();
    image.alt = 'Фото в заметке';
    image.src = photoSource(store, value);
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'icon-button';
    remove.dataset.action = 'remove-photo';
    remove.title = 'Удалить фото';
    remove.setAttribute('aria-label', remove.title);
    remove.innerHTML = trashIcon;
    figure.append(image, remove);
    area.append(figure);
  });
  area.append(suggestions);
}

export async function insertPhotos(field, files, store) {
  const active = store.activeId;
  if (files.length + store.uploads.size > 10) throw new Error('Добавляйте до 10 фото за один раз.');
  const uploads = [];
  for (const file of files) {
    if (!['image/jpeg', 'image/png', 'image/webp', 'image/gif'].includes(file.type))
      throw new Error('Выберите изображение PNG, JPEG, WebP или GIF.');
    if (file.size > 10 * 1024 * 1024) throw new Error('Размер одного фото не должен превышать 10 МБ.');
    const bitmap = await createImageBitmap(file);
    const pixels = bitmap.width * bitmap.height;
    bitmap.close();
    if (pixels > 32000000) throw new Error('Выберите фото до 32 мегапикселей.');
    const url = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(new Error('Не удалось прочитать фото.'));
      reader.readAsDataURL(file);
    });
    uploads.push({ id: createId(), note_id: active, url });
  }
  if (!field.isConnected || active !== store.activeId) return;
  for (const item of uploads) store.uploads.set(item.id, item);
  const position = field.selectionStart;
  field.setRangeText(uploads.map(item => marker(item.id)).join(''), position, field.selectionEnd, 'end');
  field.dispatchEvent(new Event('input', { bubbles: true }));
  return uploads.at(-1).id;
}
