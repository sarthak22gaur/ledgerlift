/** The rule engine finds text with regular expressions. These turn what people type into one, and back. */

const SPECIAL = /[.*+?^${}()|[\]\\]/;

export function escapeText(text: string): string {
  return text.replace(new RegExp(SPECIAL, "g"), "\\$&");
}

/** The text that a pattern stands for, or null if it is more than text. */
export function plainText(pattern: string): string | null {
  let text = "";
  for (let i = 0; i < pattern.length; i++) {
    if (pattern[i] === "\\") {
      const next = pattern[++i];
      if (!next || /\w/.test(next)) return null;
      text += next;
    } else if (SPECIAL.test(pattern[i])) return null;
    else text += pattern[i];
  }
  return text;
}

const BEFORE = "(?<!\\w)";
const AFTER = "(?!\\w)";

/** Finds "tea" in "tea house", but not in "steamworks". */
export function wholeWords(text: string): string {
  return `${BEFORE}${escapeText(text)}${AFTER}`;
}

export function fromWholeWords(pattern: string): string | null {
  if (!pattern.startsWith(BEFORE) || !pattern.endsWith(AFTER)) return null;
  return plainText(pattern.slice(BEFORE.length, -AFTER.length));
}

/** A pattern as people can read it, without its finer points. One that is too complex stays as it is. */
export function readable(pattern: string): string {
  const words = fromWholeWords(pattern);
  if (words !== null) return words;
  const simple = pattern
    .replace("(?i)", "")
    .replace(/^\^\(\?:(.*)\)\$$|^\(([^()]*)\)$/, "$1$2")
    .replace(/(?<!\\)\\b/g, "")
    .replace(/(?<!\\)\\s[*+]?| \?/g, " ")
    .replace(/(?<!\\)\.\*/g, " … ")
    .replace(/(\w)\?/g, "($1)");
  const texts = simple.split(/(?<!\\)\|/).map((text) => plainText(text.replace(/\((\w)\)/g, "\\($1\\)")));
  return texts.every((text) => text !== null) ? texts.join(" or ") : pattern;
}
