"use strict";
// el, money, dateFormat, normalize, fetchJson e showError vêm de /static/common.js.

// Dados de GET /api/catalog; applyCatalog os troca de uma vez.
let products = [];
let suggestions = [];
let notes = {};
let rejections = []; // pares [ref, ref] marcados como "não juntar"
let byRef = new Map();
let priceRatioWarn = Infinity; // vem da API, a mesma regra dos avisos das sugestões

let groups = {}; // nome -> [referências]
let groupImages = {}; // nome do grupo -> URL da imagem (editada em /produtos)
let selected = new Set();
let nameTouched = false;
let dirty = false; // há edição que o servidor ainda não confirmou

// ---- gravação no banco ----
let saving = Promise.resolve();

// Cada edição manda o mapa inteiro; as gravações vão em fila para não se atropelarem.
function persist() {
  dirty = true;
  renderStatus();
  saving = saving.then(saveGroups);
  return saving;
}

async function saveGroups() {
  if (!dirty) return;
  const sent = JSON.stringify(groups);
  try {
    // fetchJson serializa antes do primeiro await: o corpo enviado é igual a sent.
    await fetchJson("/api/groups", { method: "PUT", body: groups });
    if (JSON.stringify(groups) === sent) dirty = false;
    el("save-error").hidden = true;
  } catch (error) {
    el("save-error").textContent = `Não foi possível salvar (${error.message}). A edição continua na tela; corrija e tente de novo.`;
    el("save-error").hidden = false;
  }
  renderStatus();
}

// ---- helpers ----
function make(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

const groupOf = () => {
  const map = new Map();
  for (const [name, refs] of Object.entries(groups)) for (const ref of refs) map.set(ref, name);
  return map;
};

const priceText = (p) => (p.min === p.max ? money.format(p.min) : `${money.format(p.min)} – ${money.format(p.max)}`);
const metaText = (p) =>
  `${p.store} · cód. ${p.code} · ${p.unit} · ${p.purchases} ${p.purchases === 1 ? "compra" : "compras"} · ${priceText(p)}`;

// Classes Tailwind dos elementos que o JS cria (o build lê este arquivo).
const META = "text-sm text-muted tabular-nums";
const SMALL_BTN = "btn min-h-touch px-3 text-sm";
const DANGER_BTN = `${SMALL_BTN} border-up text-up`;

// Nome amigável (de /produtos) ou a descrição da nota.
const label = (p) => p.name ?? p.description;

function thumb(src) {
  return make("img", { src, alt: "", loading: "lazy", width: 40, height: 40, className: "h-10 w-10 shrink-0 rounded border border-line bg-white object-contain" });
}

// Título do produto: nome amigável, com a descrição da nota embaixo quando são diferentes.
function productTitle(p) {
  const title = make("div", { className: "break-words", textContent: label(p) });
  if (!p.name) return title;
  return make("div", {}, title, make("div", { className: "break-words text-sm text-muted", textContent: `na nota: ${p.description}` }));
}

const qtyFormat = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 3 });

// "Notas (N)": abre a lista de notas onde o produto aparece, cada uma com link para o PDF.
function notesBlock(ref) {
  const list = notes[ref] || [];
  if (!list.length) return make("span");
  const items = list.map((n) => {
    const label = `${dateFormat.format(new Date(`${n.date}T00:00:00`))} · nota ${n.number} · ${qtyFormat.format(n.quantity)} × ${money.format(n.price)}`;
    const body = n.href
      ? make("a", { href: n.href, target: "_blank", rel: "noopener", textContent: `${label} — abrir PDF` })
      : make("span", { textContent: `${label} — PDF ${n.file} não encontrado em data/` });
    return make("li", {}, body);
  });
  return make("details", { className: "px-3 pb-1 text-sm" },
    make("summary", { className: "flex min-h-touch cursor-pointer items-center text-accent", textContent: `Ver nota (${list.length})` }),
    make("ul", { className: `grid gap-2 pb-2 ${META} [&_a]:text-accent [&_a]:underline` }, ...items));
}

function flash(text) {
  el("status").textContent = text;
  setTimeout(() => { if (el("status").textContent === text) renderStatus(); }, 2500);
}

function renderStatus() {
  el("status").textContent = dirty ? "Alterações ainda não salvas" : "";
}

// ---- lista de produtos ----
function fillStores() {
  const stores = [...new Set(products.map((p) => p.store))].sort();
  el("store").replaceChildren(new Option("Todas", ""), ...stores.map((s) => new Option(s, s)));
}

function renderProducts() {
  const taken = groupOf();
  const terms = normalize(el("search").value).split(/\s+/).filter(Boolean);
  const store = el("store").value;
  const onlyFree = el("ungrouped").checked;
  const shown = products.filter((p) => {
    if (store && p.store !== store) return false;
    if (onlyFree && taken.has(p.ref) && !selected.has(p.ref)) return false;
    const hay = normalize(`${p.name ?? ""} ${p.description} ${p.code} ${p.store}`);
    return terms.every((t) => hay.includes(t));
  }).sort((a, b) => label(a).localeCompare(label(b), "pt-BR") || a.code.localeCompare(b.code));
  el("count").textContent = `${shown.length} de ${products.length}`;

  el("products").replaceChildren(...shown.map((p) => {
    const box = make("input", { type: "checkbox", className: "mt-0.5 h-6 w-6 shrink-0 accent-accent", checked: selected.has(p.ref), disabled: taken.has(p.ref) });
    box.addEventListener("change", () => toggle(p.ref, box.checked));
    const meta = make("div", { className: META, textContent: metaText(p) });
    if (taken.has(p.ref)) meta.append(" ", make("span", { className: "badge bg-raised text-muted", textContent: `em: ${taken.get(p.ref)}` }));
    // A linha inteira é o label: tocar em qualquer ponto marca ou desmarca.
    const row = make("label", { className: "flex min-h-touch cursor-pointer items-start gap-3 p-3" },
      box, make("div", { className: "min-w-0 flex-1" }, productTitle(p), meta));
    if (p.image) row.append(thumb(p.image));
    return make("li", { className: selected.has(p.ref) ? "bg-raised" : "" }, row, notesBlock(p.ref));
  }));
}

function toggle(ref, on) {
  if (on) selected.add(ref); else selected.delete(ref);
  renderDraft();
  renderProducts();
}

// ---- rascunho do novo grupo ----
function draftWarnings(items) {
  const warnings = [];
  if (new Set(items.map((p) => p.unit)).size > 1) {
    warnings.push("Unidades diferentes: o gráfico não junta produtos com unidades diferentes.");
  }
  const prices = items.flatMap((p) => [p.min, p.max]);
  if (prices.length && Math.max(...prices) / Math.min(...prices) > priceRatioWarn) {
    warnings.push(`Preços muito diferentes (${money.format(Math.min(...prices))} a ${money.format(Math.max(...prices))}): pode ser tamanho ou sabor distinto.`);
  }
  return warnings;
}

function renderDraft() {
  const items = [...selected].map((ref) => byRef.get(ref)).filter(Boolean);
  el("draft-hint").hidden = items.length > 0;
  el("draft").replaceChildren(...items.map((p) => {
    const remove = make("button", { className: DANGER_BTN, type: "button", textContent: "tirar" });
    remove.addEventListener("click", () => toggle(p.ref, false));
    return make("li", {},
      make("div", { className: "flex items-start gap-3 p-3" },
        make("div", { className: "min-w-0 flex-1" }, productTitle(p),
          make("div", { className: META, textContent: metaText(p) })), remove),
      notesBlock(p.ref));
  }));
  const warnings = draftWarnings(items);
  el("draft-warn").hidden = warnings.length === 0;
  el("draft-warn").textContent = warnings.join(" ");
  if (!nameTouched) el("name").value = items.length ? label(items[0]) : "";
  el("create").disabled = items.length < 2 || !el("name").value.trim();
  el("selection-bar").hidden = items.length === 0;
  el("selection-count").textContent = `${items.length} ${items.length === 1 ? "selecionado" : "selecionados"}`;
}

function createGroup() {
  const name = el("name").value.trim();
  const refs = [...selected];
  if (!name || refs.length < 2) return;
  // Mesmo nome não junta em silêncio: a seleção fica para o usuário escolher outro nome.
  if (groups[name]) { flash(`Já existe um grupo “${name}”; escolha outro nome.`); return; }
  groups[name] = refs;
  selected = new Set();
  nameTouched = false;
  persist();
  flash(`Grupo “${name}” criado`);
  renderAll();
}

// ---- sugestões ----
function renderSuggestions() {
  const taken = groupOf();
  const open = suggestions.filter((s) => s.refs.some((r) => !taken.has(r)) && s.refs.filter((r) => !taken.has(r)).length > 1);
  el("sug-count").textContent = `${open.length}`;
  el("suggestions").replaceChildren(...open.map((s) => {
    const free = s.refs.filter((r) => !taken.has(r));
    const pick = make("button", { className: SMALL_BTN, type: "button", textContent: "Selecionar" });
    pick.addEventListener("click", () => {
      selected = new Set(free);
      nameTouched = false;
      renderDraft();
      renderProducts();
      el("name").focus();
    });
    const reject = make("button", { className: DANGER_BTN, type: "button", textContent: "Não juntar" });
    reject.addEventListener("click", () => sendRejections("POST", s.refs));
    const head = make("div", { className: "flex flex-wrap items-center gap-2" }, make("strong", { className: "mr-auto min-w-0 break-words", textContent: s.name }), pick, reject);
    const meta = make("div", { className: `mt-1 ${META}` }, `${free.length} produtos · ${s.reason} · cód. ${free.map((r) => r.split(":")[1]).join(", ")} `);
    for (const w of s.warnings) meta.append(make("span", { className: "badge bg-warn-bg text-warn", textContent: w }), " ");
    return make("li", { className: s.warnings.length ? "border-l-4 border-warn p-3" : "p-3" }, head, meta);
  }));
}

// ---- rejeições ("não juntar") ----
// Cada chamada devolve o catálogo atualizado; as seleções e os grupos em edição ficam como estão.
async function sendRejections(method, refs) {
  try {
    const data = await fetchJson("/api/rejections", { method, body: refs });
    ({ suggestions, rejections = [] } = data);
    renderSuggestions();
    renderRejections();
  } catch (error) {
    flash(`Não foi possível salvar a rejeição (${error.message}).`);
  }
}

function renderRejections() {
  el("rej-count").textContent = `${rejections.length}`;
  el("rejections").replaceChildren(...rejections.map((pair) => {
    const undo = make("button", { className: SMALL_BTN, type: "button", textContent: "Desfazer" });
    undo.addEventListener("click", () => sendRejections("DELETE", pair));
    const label = pair.map((ref) => `${byRef.get(ref)?.description ?? "?"} (cód. ${ref.split(":")[1]})`).join(" × ");
    return make("li", { className: "p-3" }, make("div", { className: "flex flex-wrap items-center gap-2" }, make("span", { className: "mr-auto min-w-0 break-words", textContent: label }), undo));
  }));
}

// ---- grupos existentes ----
function renameGroup(oldName, input) {
  const name = input.value.trim();
  if (!name || name === oldName) { input.value = oldName; return; }
  if (groups[name]) { flash(`Já existe um grupo “${name}”`); input.value = oldName; return; }
  const renamed = {};
  for (const [key, refs] of Object.entries(groups)) renamed[key === oldName ? name : key] = refs;
  groups = renamed;
  // O servidor leva a imagem junto (mesmas referências, nome novo); aqui só acompanha.
  if (groupImages[oldName]) {
    groupImages[name] = groupImages[oldName];
    delete groupImages[oldName];
  }
  persist();
  renderAll();
}

function renderGroups() {
  const names = Object.keys(groups);
  el("group-count").textContent = `${names.length}`;
  el("groups").replaceChildren(...names.map((name) => {
    const nameInput = make("input", { className: "field flex-1 font-semibold", value: name, "aria-label": "Nome do grupo" });
    nameInput.addEventListener("change", () => renameGroup(name, nameInput));
    const del = make("button", { className: DANGER_BTN, type: "button", textContent: "Excluir grupo" });
    del.addEventListener("click", () => {
      if (!confirm(`Excluir o grupo “${name}”? Os produtos voltam a aparecer separados.`)) return;
      delete groups[name];
      persist();
      renderAll();
    });
    const members = groups[name].map((ref) => {
      const p = byRef.get(ref);
      const remove = make("button", { className: DANGER_BTN, type: "button", textContent: "tirar" });
      remove.addEventListener("click", () => {
        groups[name] = groups[name].filter((r) => r !== ref);
        if (!groups[name].length) delete groups[name];
        persist();
        renderAll();
      });
      // A curadoria restaurada pode citar produto que ainda não tem nota importada.
      const text = p ? `${label(p)} · cód. ${p.code} · ${p.unit} · ${priceText(p)}` : `${ref} (sem nota importada)`;
      return make("li", { className: "py-1" }, make("div", { className: "flex items-center justify-between gap-2 text-sm" }, make("span", { className: "break-words", textContent: text }), remove), notesBlock(ref));
    });
    const header = make("header", { className: "mb-2 flex items-center gap-2" }, nameInput, del);
    if (groupImages[name]) header.prepend(thumb(groupImages[name]));
    return make("li", { className: "rounded-lg border border-line p-3" }, header, make("ul", { className: "divide-y divide-line" }, ...members));
  }));
}

window.addEventListener("beforeunload", (event) => {
  if (dirty) event.preventDefault();
});

// ---- carga ----
function applyCatalog(data) {
  ({ products, suggestions, notes } = data);
  rejections = data.rejections ?? [];
  priceRatioWarn = data.price_ratio_warn;
  byRef = new Map(products.map((p) => [p.ref, p]));
  groups = structuredClone(data.groups);
  groupImages = { ...(data.group_images ?? {}) };
}

// ---- ligação ----
function renderAll() {
  renderStatus();
  renderProducts();
  renderDraft();
  renderSuggestions();
  renderRejections();
  renderGroups();
}

el("search").addEventListener("input", renderProducts);
el("store").addEventListener("change", renderProducts);
el("ungrouped").addEventListener("change", renderProducts);
el("name").addEventListener("input", () => { nameTouched = true; renderDraft(); });
el("create").addEventListener("click", createGroup);
el("clear").addEventListener("click", () => { selected = new Set(); nameTouched = false; renderDraft(); renderProducts(); });

async function start() {
  try {
    applyCatalog(await fetchJson("/api/catalog"));
  } catch (error) {
    showError("os produtos", error);
    return;
  }
  fillStores();
  renderAll();
}

start();
