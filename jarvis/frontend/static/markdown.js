// Markdown -> DOM nodes, for replies the server marked as Markdown. It only ever makes elements and text nodes (never
// innerHTML), so nothing in a reply can become markup. Links open in the browser; pictures aren't loaded.
"use strict";

const Markdown = (() => {
  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  }

  // `code`, **bold**, *italic*, ~~gone~~, [text](https://...), bare https links
  const INLINE = /(`+)([^`]+?)\1|\*\*(.+?)\*\*|__(.+?)__|\*(?!\s)([^*\n]+?)\*|~~(.+?)~~|\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>)\]]+[^\s<>)\].,!?;:])/g;

  function inline(parent, text) {
    let last = 0;
    for (const m of text.matchAll(INLINE)) {
      if (m.index > last) parent.appendChild(document.createTextNode(text.slice(last, m.index)));
      last = m.index + m[0].length;
      if (m[2] != null) parent.appendChild(el("code", "", m[2]));
      else if (m[3] != null || m[4] != null) inline(parent.appendChild(el("strong")), m[3] ?? m[4]);
      else if (m[5] != null) inline(parent.appendChild(el("em")), m[5]);
      else if (m[6] != null) inline(parent.appendChild(el("s")), m[6]);
      else {
        const a = el("a", "", m[7] ?? m[9]);
        a.href = m[8] ?? m[9];
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        parent.appendChild(a);
      }
    }
    if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
    return parent;
  }

  function codeBlock(language, code) {
    const box = el("div", "code");
    const head = box.appendChild(el("div", "code-head"));
    head.appendChild(el("span", "", language || "code"));
    const copy = head.appendChild(el("button", "copy-code", "Copy"));
    copy.type = "button";
    const pre = box.appendChild(el("pre"));
    pre.tabIndex = 0;
    pre.appendChild(el("code", "", code));
    return box;
  }

  const cells = (line) => line.trim().replace(/^\||\|$/g, "").split(/(?<!\\)\|/).map((c) => c.trim().replace(/\\\|/g, "|"));
  const ITEM = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;

  function table(lines) {
    const wrap = el("div", "table-wrap");
    wrap.tabIndex = 0;
    const t = wrap.appendChild(el("table"));
    const head = t.appendChild(el("thead")).appendChild(el("tr"));
    const names = cells(lines[0]);
    names.forEach((c) => { const th = inline(el("th"), c); th.scope = "col"; head.appendChild(th); });
    const body = t.appendChild(el("tbody"));
    for (const line of lines.slice(2)) {
      const row = body.appendChild(el("tr")), found = cells(line);
      names.forEach((_, i) => row.appendChild(inline(el("td"), found[i] ?? "")));
    }
    return wrap;
  }

  function list(lines) {  // nested by indentation
    const root = document.createDocumentFragment(), stack = [];
    let item = null;
    for (const line of lines) {
      const m = line.match(ITEM);
      if (!m) { if (item) inline(item, " " + line.trim()); continue; }
      const indent = m[1].replace(/\t/g, "    ").length, ordered = /\d/.test(m[2]);
      while (stack.length && indent < stack[stack.length - 1].indent) stack.pop();
      let top = stack[stack.length - 1];
      if (!top || indent > top.indent + 1) {
        const node = el(ordered ? "ol" : "ul");
        if (ordered && parseInt(m[2], 10) > 1) node.start = parseInt(m[2], 10);
        (top && item ? item : root).appendChild(node);
        top = { indent, node };
        stack.push(top);
      }
      item = inline(top.node.appendChild(el("li")), m[3]);
    }
    return root;
  }

  function render(text) {
    const out = document.createDocumentFragment(), lines = String(text).replace(/\r/g, "").split("\n");
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i++; continue; }
      const fence = line.match(/^\s*(`{3,}|~{3,})\s*([\w+#.-]*)/);
      if (fence) {
        const code = [];
        for (i++; i < lines.length && !lines[i].trim().startsWith(fence[1]); i++) code.push(lines[i]);
        i++;
        out.appendChild(codeBlock(fence[2], code.join("\n")));
        continue;
      }
      const heading = line.match(/^\s{0,3}(#{1,6})\s+(.*?)\s*#*$/);
      if (heading) { out.appendChild(inline(el(heading[1].length < 3 ? "h3" : "h4"), heading[2])); i++; continue; }
      if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(line)) { out.appendChild(el("hr")); i++; continue; }
      if (line.includes("|") && /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(lines[i + 1] || "") && lines[i + 1].includes("|")) {
        const rows = [];
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) rows.push(lines[i++]);
        out.appendChild(table(rows));
        continue;
      }
      if (/^\s*>/.test(line)) {
        const quoted = [];
        while (i < lines.length && /^\s*>/.test(lines[i])) quoted.push(lines[i++].replace(/^\s*>\s?/, ""));
        out.appendChild(el("blockquote")).appendChild(render(quoted.join("\n")));
        continue;
      }
      if (ITEM.test(line)) {
        const items = [];
        while (i < lines.length && lines[i].trim() && (ITEM.test(lines[i]) || /^\s+/.test(lines[i]))) items.push(lines[i++]);
        out.appendChild(list(items));
        continue;
      }
      const para = [line.trim()];
      for (i++; i < lines.length && lines[i].trim() && !ITEM.test(lines[i]) && !/^\s*(```|~~~|#{1,6}\s|>)/.test(lines[i])
           && !(lines[i].includes("|") && /-{2,}/.test(lines[i + 1] || "")); i++) para.push(lines[i].trim());
      const p = el("p");
      para.forEach((t, n) => { if (n) p.appendChild(el("br")); inline(p, t); });
      out.appendChild(p);
    }
    return out;
  }

  return { render };
})();

if (typeof module !== "undefined") module.exports = Markdown;  // tests
