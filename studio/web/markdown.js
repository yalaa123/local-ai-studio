/* Chat replies as formatted text. Everything is escaped first, so a reply can
   never add its own HTML; only the tags written here appear. */
const escapeHtml = s => s.replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function inlineMarkdown(text) {
  const codes = [];
  let s = escapeHtml(text.replace(/\u0000/g, "")).replace(/`([^`]+)`/g, (_, c) => `\u0000${codes.push(c) - 1}\u0000`);
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2">$1</a>')
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*\w])\*([^*\s][^*]*)\*(?!\w)/g, "$1<em>$2</em>");
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[i]}</code>`);
}

function markdown(text) {
  const lines = text.replace(/\r/g, "").split("\n"), out = [];
  const item = /^\s*(?:([-*+])|(\d+)[.)])\s+(.*)$/;
  const special = l => !l.trim() || /^\s*```/.test(l) || /^#{1,6}\s/.test(l) || item.test(l) || /^\s*>/.test(l) || /^\s*([-*_])(\s*\1){2,}\s*$/.test(l);
  for (let i = 0; i < lines.length;) {
    const l = lines[i];
    if (!l.trim()) { i++; continue; }
    if (/^\s*```/.test(l)) {
      const code = []; i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i++]);
      i++; out.push(`<pre><code>${escapeHtml(code.join("\n"))}</code><button data-copy>Copy</button></pre>`); continue;
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(l)) { out.push("<hr>"); i++; continue; }
    const head = l.match(/^#{1,6}\s+(.*)$/);
    if (head) { out.push(`<h3>${inlineMarkdown(head[1])}</h3>`); i++; continue; }
    if (/^\s*>/.test(l)) {
      const quote = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) quote.push(lines[i++].replace(/^\s*>\s?/, ""));
      out.push(`<blockquote>${quote.map(inlineMarkdown).join("<br>")}</blockquote>`); continue;
    }
    if (l.includes("|") && /^[\s|:-]*-[\s|:-]*$/.test(lines[i + 1] || "") && lines[i + 1].includes("|")) {
      const cells = r => r.trim().replace(/^\||\|$/g, "").split("|").map(c => inlineMarkdown(c.trim()));
      let table = `<tr>${cells(l).map(c => `<th>${c}</th>`).join("")}</tr>`; i += 2;
      while (i < lines.length && lines[i].includes("|")) table += `<tr>${cells(lines[i++]).map(c => `<td>${c}</td>`).join("")}</tr>`;
      out.push(`<table>${table}</table>`); continue;
    }
    const first = l.match(item);
    if (first) {
      const tag = first[1] ? "ul" : "ol", items = [];
      while (i < lines.length) {
        const m = lines[i].match(item);
        if (m && (m[1] ? "ul" : "ol") === tag) items.push(m[3]);
        else if (m && /^\s{2,}/.test(lines[i])) items[items.length - 1] += "\n\u2022 " + m[3];
        else if (!m && /^\s{2,}\S/.test(lines[i])) items[items.length - 1] += "\n" + lines[i].trim();
        else if (!lines[i].trim() && item.test(lines[i + 1] || "")) { i++; continue; }
        else break;
        i++;
      }
      out.push(`<${tag}${first[2] ? ` start="${+first[2]}"` : ""}>${items.map(t => `<li>${t.split("\n").map(inlineMarkdown).join("<br>")}</li>`).join("")}</${tag}>`); continue;
    }
    const para = [];
    do para.push(lines[i++]); while (i < lines.length && !special(lines[i]));
    out.push(`<p>${para.map(inlineMarkdown).join("<br>")}</p>`);
  }
  return out.join("");
}
