// Turns the page into text, in reading order. Everything that can be used gets a number: [12 link] About us
// The elements themselves are kept in window.__backflip, so that a number always means what was read.
() => {
  const items = [], out = [];
  const BLOCK = /^(P|DIV|LI|UL|OL|TR|TABLE|SECTION|ARTICLE|HEADER|FOOTER|MAIN|NAV|ASIDE|FORM|FIELDSET|DL|DT|DD|BR|HR|PRE|BLOCKQUOTE|H[1-6]|FIGURE|DETAILS|SUMMARY)$/;
  const SKIP = /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|SVG|CANVAS|VIDEO|AUDIO|IFRAME|OBJECT|HEAD|OPTION)$/;
  const tidy = (text, most) => (text || "").replace(/\s+/g, " ").trim().slice(0, most);
  const labelled = (e) => {
    if (!e.labels || !e.labels.length) return "";
    const copy = e.labels[0].cloneNode(true);
    copy.querySelectorAll("input,select,textarea,button,script,style").forEach((inner) => inner.remove());
    return copy.textContent;
  };
  const name = (e) => {
    const by = (e.getAttribute("aria-labelledby") || "").split(/\s+/).map((id) => id && document.getElementById(id)).filter(Boolean);
    return tidy(e.getAttribute("aria-label") || by.map((l) => l.innerText).join(" ")
      || labelled(e) || e.getAttribute("placeholder") || e.innerText
      || e.getAttribute("title") || e.getAttribute("alt") || (e.querySelector && (e.querySelector("img[alt]") || {}).alt)
      || (/^(submit|button|reset)$/.test(e.type) && e.value) || e.name || "", 120);
  };
  const shown = (e) => {
    const style = getComputedStyle(e);
    return style.display !== "none" && style.visibility !== "hidden" && style.opacity !== "0" && !(e.getAttribute("aria-hidden") === "true");
  };
  const add = (e, kind, more) => {
    const form = e.closest("form");
    const boxes = form ? [...form.querySelectorAll("input,textarea,select")].filter((b) => !/^(hidden|submit|button|reset|image)$/.test(b.type)) : [];
    const search = (b) => b.type === "search" || b.getAttribute("role") === "searchbox" || /^(q|query|search|s|keyword|keywords|search_query)$/i.test(b.name || "");
    items.push(e);
    const info = {
      id: items.length, kind, name: name(e), tag: e.tagName, type: (e.type || "").toString().toLowerCase(), href: e.href && e.href.baseVal === undefined ? String(e.href) : "",
      hints: [e.name, e.id, e.autocomplete, e.getAttribute("aria-label"), e.getAttribute("placeholder"), labelled(e)].filter(Boolean).join(" ").slice(0, 300),
      submits: !!form && (/^(submit|image)$/.test(e.type || "")), in_form: !!form,
      search: (kind === "box" && search(e)) || !!form && (form.getAttribute("role") === "search" || boxes.length <= 2 && boxes.some(search)), ...more,
    };
    out.push({ info });
  };
  const walk = (node) => {
    if (node.nodeType === 3) { const text = node.nodeValue.replace(/\s+/g, " "); if (text.trim()) out.push({ text }); return; }
    if (node.nodeType !== 1 && node.nodeType !== 11) return;
    if (node.nodeType === 1) {
      if (SKIP.test(node.tagName.toUpperCase()) || !shown(node)) return;
      const tag = node.tagName, role = node.getAttribute("role") || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || node.isContentEditable && !node.parentElement.isContentEditable) {
        if (node.type === "hidden") return;
        if (/^(submit|button|reset|image)$/.test(node.type)) return add(node, "button", {});
        if (/^(checkbox|radio)$/.test(node.type)) return add(node, "tick", { on: node.checked });
        const secret = node.type === "password";
        if (tag === "SELECT") return add(node, "list", { value: tidy((node.selectedOptions[0] || {}).text, 80), options: [...node.options].slice(0, 40).map((o) => tidy(o.text, 60)) });
        return add(node, "box", { value: secret ? "" : tidy(node.value === undefined ? node.innerText : node.value, 200) });
      }
      const link = tag === "A" && node.href, button = tag === "BUTTON" || tag === "SUMMARY" || /^(button|link|tab|menuitem|option|checkbox|switch)$/.test(role);
      if (link || button) {
        const block = node.querySelector("h1,h2,h3,h4,p,div,table") && node.innerText.length > 120;
        add(node, link ? "link" : "button", {});
        if (!block) return;
      }
      const line = BLOCK.test(tag), heading = /^H[1-6]$/.test(tag);
      if (line) out.push({ line: heading ? "\n# " : "" });
      if (tag === "TD" || tag === "TH") out.push({ text: " | " });
      if (tag === "IMG" && node.alt) out.push({ text: ` (picture: ${tidy(node.alt, 80)}) ` });
      if (node.shadowRoot) walk(node.shadowRoot);
      for (const child of node.childNodes) walk(child);
      if (line) out.push({ line: "" });
      return;
    }
    for (const child of node.childNodes) walk(child);
  };
  if (document.body) walk(document.body);
  window.__backflip = items;
  return { title: document.title, url: location.href, parts: out.slice(0, 20000) };
}
