"use strict";
// Nome amigável e imagem de cada produto (grupo ou código solto), via /api/product-info.
// A imagem é reduzida aqui no navegador antes do envio: o servidor só guarda e confere o formato.
// el, normalize, fetchJson e showError vêm de /static/common.js.

const IMAGE_SIDE = 400; // lado maior da imagem enviada, em px
const IMAGE_QUALITY = 0.85;
const PAGE = 60; // linhas desenhadas de cada vez

let entries = [];
let shownLimit = PAGE;

const keyOf = (entry) => `${entry.kind}:${entry.key}`;

function make(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

function flash(text) {
  el("status").textContent = text;
  setTimeout(() => { if (el("status").textContent === text) el("status").textContent = ""; }, 2500);
}

// JPEG com fundo branco: PNG transparente não fica preto, e todo navegador gera JPEG.
async function shrink(file) {
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, IMAGE_SIDE / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(bitmap.width * scale));
  canvas.height = Math.max(1, Math.round(bitmap.height * scale));
  const context = canvas.getContext("2d");
  context.fillStyle = "#fff";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  bitmap.close();
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", IMAGE_QUALITY));
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

async function send(url, body, done) {
  try {
    entries = await fetchJson(url, { method: "PUT", body });
    el("error").hidden = true;
    flash(done);
    return true;
  } catch (error) {
    el("error").textContent = `Não foi possível salvar (${error.message}).`;
    el("error").hidden = false;
    return false;
  }
}

function thumb(entry) {
  if (entry.image) {
    return make("img", {
      src: entry.image, alt: "", loading: "lazy", width: 64, height: 64,
      className: "h-16 w-16 shrink-0 rounded-lg border border-line bg-white object-contain",
    });
  }
  return make("div", {
    className: "flex h-16 w-16 shrink-0 items-center justify-center rounded-lg border border-dashed border-line text-xs text-muted",
    textContent: "sem imagem",
  });
}

function row(entry) {
  const isGroup = entry.kind === "group";
  const id = `name-${keyOf(entry)}`;
  const input = make("input", {
    id, value: entry.name ?? "", autocomplete: "off", className: "field",
    placeholder: entry.descriptions[0] ?? "", required: isGroup,
  });
  const label = make("label", { htmlFor: id, className: "text-sm text-muted", textContent: isGroup ? "Nome do grupo" : "Nome amigável" });
  input.addEventListener("change", async () => {
    const name = input.value.trim();
    if (isGroup && !name) {
      input.value = entry.key;
      return flash("O grupo precisa de um nome.");
    }
    const ok = await send("/api/product-info/name", { kind: entry.kind, key: entry.key, name: name || null },
      name ? "Nome salvo" : "Nome apagado: volta a descrição da nota");
    if (!ok) return;
    // Renomear um grupo muda a chave dele; a linha é trocada pela nova, sem redesenhar a lista toda.
    const updated = entries.find((e) => e.kind === entry.kind && e.key === (isGroup ? name : entry.key));
    if (updated) replaceRow(entry, updated);
  });

  const file = make("input", { type: "file", accept: "image/*", className: "sr-only" });
  const pick = make("label", {
    className: "btn cursor-pointer text-sm focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent",
  }, entry.own_image ? "Trocar imagem" : "Pôr imagem", file);
  file.addEventListener("change", async () => {
    if (!file.files.length) return;
    let image;
    try {
      image = await shrink(file.files[0]);
    } catch {
      el("error").textContent = "Não foi possível ler essa imagem. Tente uma foto em JPEG ou PNG.";
      el("error").hidden = false;
      return;
    }
    if (await send("/api/product-info/image", { kind: entry.kind, key: entry.key, image }, "Imagem salva")) {
      replaceRow(entry, entries.find((e) => keyOf(e) === keyOf(entry)));
    }
  });
  const actions = make("div", { className: "flex flex-wrap gap-2" }, pick);
  if (entry.own_image) {
    const remove = make("button", { type: "button", className: "btn text-sm text-warn", textContent: "Tirar imagem" });
    remove.addEventListener("click", async () => {
      if (await send("/api/product-info/image", { kind: entry.kind, key: entry.key, image: null }, "Imagem tirada")) {
        replaceRow(entry, entries.find((e) => keyOf(e) === keyOf(entry)));
      }
    });
    actions.append(remove);
  } else if (entry.image) {
    actions.append(make("span", { className: "self-center text-xs text-muted", textContent: "imagem de um produto do grupo" }));
  }

  const meta = isGroup
    ? `Grupo · ${entry.descriptions.length} ${entry.descriptions.length === 1 ? "código" : "códigos"}: ${entry.descriptions.join(", ")}`
    : `Na nota: ${entry.descriptions[0]}`;
  const details = `${entry.stores.join(", ")} · ${entry.purchases} ${entry.purchases === 1 ? "compra" : "compras"}`;
  const li = make("li", { className: "flex gap-3 p-3" },
    thumb(entry),
    make("div", { className: "grid min-w-0 flex-1 gap-1" },
      label, input,
      make("p", { className: "break-words text-sm text-muted", textContent: meta }),
      make("p", { className: "text-xs text-muted", textContent: details }),
      actions));
  li.dataset.key = keyOf(entry);
  return li;
}

function replaceRow(old, updated) {
  const current = el("entries").querySelector(`li[data-key="${CSS.escape(keyOf(old))}"]`);
  if (current && updated) current.replaceWith(row(updated));
}

function matches(entry, terms, filter) {
  if (filter === "no-image" && entry.image) return false;
  if (filter === "no-name" && (entry.kind === "group" || entry.name)) return false;
  if (filter === "group" && entry.kind !== "group") return false;
  const hay = normalize(`${entry.name ?? ""} ${entry.descriptions.join(" ")} ${entry.stores.join(" ")} ${entry.key}`);
  return terms.every((term) => hay.includes(term));
}

function render() {
  const terms = normalize(el("search").value).split(/\s+/).filter(Boolean);
  const shown = entries.filter((entry) => matches(entry, terms, el("filter").value));
  const list = el("entries");
  list.replaceChildren(...shown.slice(0, shownLimit).map(row));
  el("count").textContent = shown.length > shownLimit
    ? `Mostrando ${shownLimit} de ${shown.length}.`
    : `${shown.length} ${shown.length === 1 ? "produto" : "produtos"}.`;
  if (shown.length > shownLimit) {
    const more = make("button", { type: "button", className: "btn w-full", textContent: "Mostrar mais" });
    more.addEventListener("click", () => { shownLimit += PAGE; render(); });
    list.append(make("li", { className: "p-3" }, more));
  }
}

function resetAndRender() {
  shownLimit = PAGE;
  render();
}

el("search").addEventListener("input", resetAndRender);
el("filter").addEventListener("change", resetAndRender);

fetchJson("/api/product-info").then((data) => {
  entries = data;
  render();
}, (error) => showError("os produtos", error));
