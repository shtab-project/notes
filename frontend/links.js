/** Links and tags inside the text of a note, outside of code. */
const wikiPattern = /\[\[([^\[\]\n|]+)(?:\|([^\[\]\n]+))?\]\]/g;
const tagPattern = /(^|[\s(])#([\p{L}\p{N}_-]+(?:\/[\p{L}\p{N}_-]+)*)/gu;

const codePattern = /^[ \t]*```[^\n]*(?:\n|$)[\s\S]*?(?:^[ \t]*```[^\n]*$|$(?![\s\S]))|`[^`\n]*`/gm;
const markdownTokens = (source) => source.replace(codePattern, '');

export function rewriteWikiLinks(source, rewrite) {
  const pattern = new RegExp(`${codePattern.source}|${wikiPattern.source}`, 'gm');
  return source.replace(pattern, (full, target, alias) => {
    if (!target) return full;
    const next = rewrite(target.trim());
    return next === target.trim() ? full : `[[${next}${alias ? `|${alias}` : ''}]]`;
  });
}

export function wikiLinks(source) {
  return [...markdownTokens(source).matchAll(wikiPattern)].map((match) => match[1].trim());
}

export function tags(source) {
  return [...new Set([...markdownTokens(source).matchAll(tagPattern)].map((match) => match[2].toLocaleLowerCase('ru')))];
}
