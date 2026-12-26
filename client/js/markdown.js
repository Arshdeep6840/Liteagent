// Safe, zero-dependency Markdown renderer with syntax highlighting & tables.
import { icon } from "./icons.js";

export function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

const KEYWORDS = {
  py: /\b(async|await|def|class|return|import|from|as|if|elif|else|for|while|try|except|finally|with|raise|yield|lambda|pass|break|continue|True|False|None|and|or|not|in|is)\b/g,
  js: /\b(const|let|var|function|return|async|await|import|export|from|default|class|new|if|else|for|while|try|catch|finally|throw|true|false|null|undefined|typeof|instanceof|switch|case|break)\b/g,
  sh: /\b(if|then|else|elif|fi|for|do|done|while|case|esac|export|echo|cd|ls|rm|cp|mv|mkdir|grep|cat|curl|python|uv|git|flutter|adb)\b/g,
  sql: /\b(SELECT|FROM|WHERE|INSERT|INTO|VALUES|UPDATE|SET|DELETE|CREATE|TABLE|INDEX|JOIN|LEFT|INNER|ON|AND|OR|NOT|NULL|ORDER|BY|GROUP|LIMIT|OFFSET|AS|PRIMARY|KEY|FOREIGN|REFERENCES)\b/gi,
};

function highlightCode(raw, lang) {
  const norm = (lang || "").toLowerCase();
  const group =
    ["python", "py"].includes(norm) ? "py" :
    ["js", "javascript", "ts", "typescript", "jsx", "tsx"].includes(norm) ? "js" :
    ["bash", "sh", "shell", "zsh", "ps1", "powershell", "cmd"].includes(norm) ? "sh" :
    norm === "sql" ? "sql" :
    norm === "json" ? "json" : null;

  const escaped = escapeHtml(raw);
  if (!group) return escaped;

  if (group === "json") {
    return escaped
      .replace(/(&quot;(?:\\.|[^&])*?&quot;)(\s*:)/g, '<span class="syn-prop">$1</span>$2')
      .replace(/:\s*(&quot;(?:\\.|[^&])*?&quot;)/g, ': <span class="syn-str">$1</span>')
      .replace(/\b(-?\d+(?:\.\d+)?)\b/g, '<span class="syn-num">$1</span>')
      .replace(/\b(true|false|null)\b/g, '<span class="syn-kw">$1</span>');
  }

  // Single-pass token preservation so comments/strings aren't re-highlighted inside spans
  const tokens = [];
  const stash = (cls, text) => {
    const id = `\u0000${tokens.length}\u0000`;
    tokens.push(`<span class="${cls}">${text}</span>`);
    return id;
  };

  let out = escaped;
  if (group === "py" || group === "sh") {
    out = out.replace(/(#[^\n]*)/g, (m) => stash("syn-com", m));
  } else if (group === "js") {
    out = out
      .replace(/(\/\/[^\n]*)/g, (m) => stash("syn-com", m))
      .replace(/(\/\*[\s\S]*?\*\/)/g, (m) => stash("syn-com", m));
  } else if (group === "sql") {
    out = out.replace(/(--[^\n]*)/g, (m) => stash("syn-com", m));
  }

  out = out.replace(/(&quot;(?:\\.|[^&\n])*?&quot;|&#39;(?:\\.|[^&\n])*?&#39;)/g, (m) =>
    stash("syn-str", m)
  );
  out = out.replace(KEYWORDS[group], (m) => stash("syn-kw", m));
  out = out.replace(/\b(\d+(?:\.\d+)?)\b/g, (m) => stash("syn-num", m));
  out = out.replace(/\u0000(\d+)\u0000/g, (_, idx) => tokens[Number(idx)]);
  return out;
}

function safeUrl(url) {
  const trimmed = String(url || "").trim();
  if (/^https?:\/\//i.test(trimmed) || /^mailto:/i.test(trimmed)) return trimmed;
  return "";
}

function renderInline(text) {
  const codes = [];
  let s = escapeHtml(text).replace(/`([^`\n]+)`/g, (_, code) => {
    const idx = codes.length;
    codes.push(`<code>${code}</code>`);
    return `\u0001${idx}\u0001`;
  });

  s = s.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, href) => {
    const clean = safeUrl(href.replace(/&amp;/g, "&"));
    if (!clean) return label;
    return `<a href="${escapeHtml(clean)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
  });
  s = s.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/__([^_\n]+)__/g, "<strong>$1</strong>");
  s = s.replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
  s = s.replace(/(^|[^\*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");
  s = s.replace(/\u0001(\d+)\u0001/g, (_, i) => codes[Number(i)]);
  return s;
}

function isTableSep(line) {
  return /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line);
}

function parseTableCells(line) {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());
}

export function renderMarkdown(source, { streaming = false } = {}) {
  const raw = String(source || "");
  if (!raw.trim()) return "";

  const lines = raw.replace(/\r\n/g, "\n").split("\n");
  const out = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    // Fenced code block (handles unclosed fence during streaming)
    const fence = line.match(/^```([a-zA-Z0-9_+\-]*)\s*$/);
    if (fence) {
      const lang = fence[1] || "text";
      const codeLines = [];
      i++;
      while (i < lines.length && !/^```\s*$/.test(lines[i])) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      const codeRaw = codeLines.join("\n");
      const encoded = encodeURIComponent(codeRaw);
      out.push(
        `<div class="code-block">` +
          `<div class="code-head"><span>${escapeHtml(lang)}</span>` +
          `<button type="button" class="code-copy-btn" data-copy="${escapeHtml(encoded)}">` +
          `${icon("copy", "icon-sm")}<span>Copy</span></button></div>` +
          `<pre><code>${highlightCode(codeRaw, lang)}</code></pre>` +
        `</div>`
      );
      continue;
    }

    // Blank line
    if (!line.trim()) {
      i++;
      continue;
    }

    // Horizontal rule
    if (/^\s*([-*_])\1{2,}\s*$/.test(line)) {
      out.push("<hr/>");
      i++;
      continue;
    }

    // Heading
    const heading = line.match(/^(#{1,4})\s+(.+)$/);
    if (heading) {
      const lvl = heading[1].length;
      out.push(`<h${lvl}>${renderInline(heading[2])}</h${lvl}>`);
      i++;
      continue;
    }

    // Blockquote
    if (/^\s*>\s?/.test(line)) {
      const qLines = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        qLines.push(lines[i].replace(/^\s*>\s?/, ""));
        i++;
      }
      out.push(`<blockquote>${qLines.map(renderInline).join("<br/>")}</blockquote>`);
      continue;
    }

    // Table
    if (line.includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      const headers = parseTableCells(line);
      i += 2;
      const rows = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        rows.push(parseTableCells(lines[i]));
        i++;
      }
      const thead = `<thead><tr>${headers.map((h) => `<th>${renderInline(h)}</th>`).join("")}</tr></thead>`;
      const tbody = `<tbody>${rows
        .map((r) => `<tr>${headers.map((_, idx) => `<td>${renderInline(r[idx] || "")}</td>`).join("")}</tr>`)
        .join("")}</tbody>`;
      out.push(`<div class="table-scroll"><table>${thead}${tbody}</table></div>`);
      continue;
    }

    // Unordered list
    if (/^\s*[-*+]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        items.push(`<li>${renderInline(lines[i].replace(/^\s*[-*+]\s+/, ""))}</li>`);
        i++;
      }
      out.push(`<ul>${items.join("")}</ul>`);
      continue;
    }

    // Ordered list
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(`<li>${renderInline(lines[i].replace(/^\s*\d+[.)]\s+/, ""))}</li>`);
        i++;
      }
      out.push(`<ol>${items.join("")}</ol>`);
      continue;
    }

    // Paragraph (stop before block starts)
    const pLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^```/.test(lines[i]) &&
      !/^#{1,4}\s+/.test(lines[i]) &&
      !/^\s*>\s?/.test(lines[i]) &&
      !/^\s*[-*+]\s+/.test(lines[i]) &&
      !/^\s*\d+[.)]\s+/.test(lines[i]) &&
      !/^\s*([-*_])\1{2,}\s*$/.test(lines[i]) &&
      !(lines[i].includes("|") && i + 1 < lines.length && isTableSep(lines[i + 1]))
    ) {
      pLines.push(lines[i]);
      i++;
    }
    out.push(`<p>${pLines.map(renderInline).join("<br/>")}</p>`);
  }

  let html = out.join("");
  if (streaming) {
    html += '<span class="stream-cursor" aria-hidden="true"></span>';
  }
  return html;
}
