const HEAD_MARKER = 'meta[name="mountaineer-head"]';

/*
 * Head tags that come from page metadata sit between two marker tags. New tags
 * are parsed up front so stylesheets can finish loading before the swap, and
 * tags that both pages share are left in place.
 */
export async function prepareHead(html) {
  const [start, end] = document.querySelectorAll(HEAD_MARKER);
  if (!start || !end) return { commit() {} };

  const current = [];
  for (let node = start.nextSibling; node && node !== end; node = node.nextSibling) {
    current.push(node);
  }

  const template = document.createElement("template");
  template.innerHTML = html;
  const incoming = Array.from(template.content.childNodes).filter(
    (node) => node.nodeType === Node.ELEMENT_NODE,
  );

  const kept = new Set();
  const added = [];
  for (const node of incoming) {
    const match = current.find(
      (existing) => !kept.has(existing) && existing.isEqualNode(node),
    );
    if (match) {
      kept.add(match);
    } else {
      added.push(executable(node));
    }
  }

  const stylesheets = added.filter(
    (node) => node.tagName === "LINK" && node.rel === "stylesheet",
  );
  await Promise.all(
    stylesheets.map(
      (link) =>
        new Promise((resolve) => {
          link.addEventListener("load", resolve, { once: true });
          link.addEventListener("error", resolve, { once: true });
          end.before(link);
        }),
    ),
  );

  return {
    commit() {
      for (const node of current) {
        if (!kept.has(node)) node.remove();
      }
      for (const node of added) {
        if (!stylesheets.includes(node)) end.before(node);
      }
    },
  };
}

function executable(node) {
  // Parsed scripts never run; a script created through the DOM does.
  if (node.tagName !== "SCRIPT") return node;
  const script = document.createElement("script");
  for (const attribute of node.attributes) {
    script.setAttribute(attribute.name, attribute.value);
  }
  script.textContent = node.textContent;
  return script;
}
