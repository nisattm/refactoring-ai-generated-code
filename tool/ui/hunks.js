"use strict";
/* Stage 2 (Week 8): accept or reject each change of the result diff and download the file with the chosen changes
   (the user's request, as in Cursor). Loaded after app.js and uses its helpers. By default every change is accepted:
   that file is the one the stopper tested. Any other choice is a file nobody tested, and the screen says so.

   The changes come from the two full texts that the Stage 1 diff already has (original and refactored): with Monaco
   they are its line changes (getLineChanges), in the plain view the hunks of the unified diff. Before the choice is
   offered, merging with every change accepted must give the refactored text and with none the original; otherwise
   the choice stays off. */

let hunkWidgetCount = 0; // Monaco content widget ids must be unique per page
// What the version with every change accepted passed: the stopper with tests, or (no test ran: 0 of 0 or the
// engine's no_tests) only the signature check. Any other choice passed nothing.
const PICK_TEXT = {
  tested: {default: "Varsayılan: hepsi kabul. Testlerden ve imza kontrolünden geçen hal budur.",
           warning: "Bu seçim test edilmedi. Yalnızca hepsi kabul edilmiş hal testlerden geçti."},
  untested: {default: "Varsayılan: hepsi kabul. Test koşulmadı; bu hal yalnızca imza kontrolünden geçti.",
             warning: "Bu seçim hiç kontrol edilmedi. Yalnızca hepsi kabul edilmiş hal imza kontrolünden geçti."},
};

/** The controls of one diff. renderDiff (app.js) calls exactly one of useMonaco, useUnified or disable. tested:
    whether a generated test ran on the accepted code (app.js, testsRan). */
function hunkPicker(file, original, modified, tested) {
  const texts = tested ? PICK_TEXT.tested : PICK_TEXT.untested;
  const name = String(file || "main.py").split("/").pop();
  const plain = (text) => text.replace(/\r\n?/g, "\n");
  const crlf = typeof original === "string" && original.includes("\r\n"); // the download keeps the original's line ends
  let changes = [], accepted = [], merge = null, reveal = null, paint = () => {};

  const count = el("span", {class: "hunk-count", "aria-live": "polite"});
  const acceptAll = el("button", {type: "button", class: "ghost small", text: "Tümünü kabul et"});
  const rejectAll = el("button", {type: "button", class: "ghost small", text: "Tümünü reddet"});
  const download = el("button", {type: "button", class: "primary small", text: "Seçilenlerle indir"});
  const warning = el("p", {class: "banner warn hunk-warning", role: "status", hidden: true, text: texts.warning});
  const note = el("p", {class: "muted small hunk-note", text: "Değişiklikler hazırlanıyor…"});
  const list = el("ol", {class: "hunk-list"});
  const details = el("details", {class: "hunk-details", hidden: true},
    el("summary", {text: "Değişiklikleri tek tek seç"}), list);
  const bar = el("div", {class: "hunk-bar"}, count, el("span", {class: "hunk-buttons"}, acceptAll, rejectAll, download));
  const node = el("div", {class: "hunks", role: "group", "aria-label": "Değişiklikleri kabul et ya da reddet"},
    bar, warning, note, details);
  setEnabled(false);

  function setEnabled(on) {
    for (const button of [acceptAll, rejectAll, download]) button.disabled = !on;
  }

  function disable(reason) {
    changes = [];
    merge = null;
    setEnabled(false);
    details.hidden = true;
    warning.hidden = true;
    count.textContent = "";
    bar.hidden = true; // nothing to accept, reject or download
    if (reason === null) node.hidden = true; // no diff at all, or the diff's own note says why
    else note.textContent = `Değişiklikler tek tek seçilemiyor: ${lower(reason.slice(0, 1))}${reason.slice(1)}.`;
  }

  /** found: [{oFrom, oTo, mFrom, mTo}] as 0-based, end-exclusive line ranges of the original and the new text. */
  function offer(found, mergeWith, revealWith, paintWith) {
    const before = plain(original), after = plain(modified);
    if (!found.length) return disable("fark yok");
    if (mergeWith(found.map(() => true)) !== after || mergeWith(found.map(() => false)) !== before) {
      return disable("değişiklikler ayrı ayrı birleştirilemedi");
    }
    changes = found;
    accepted = found.map(() => true);
    merge = mergeWith;
    reveal = revealWith;
    paint = paintWith || (() => {});
    note.textContent = `${texts.default} Reddedilen değişiklik dosyada eski haliyle kalır.`;
    setEnabled(true);
    bar.hidden = false;
    details.hidden = false;
    renderList(before.split("\n"), after.split("\n"));
    update();
  }

  function renderList(oldLines, newLines) {
    list.replaceChildren(...changes.map((change, i) => {
      const box = el("input", {type: "checkbox", checked: true, "data-index": i});
      box.addEventListener("change", () => set(i, box.checked));
      const added = change.mTo - change.mFrom, removed = change.oTo - change.oFrom;
      const first = (added ? newLines[change.mFrom] : oldLines[change.oFrom]) || "";
      const where = added ? `satır ${lineRange(change.mFrom, change.mTo)}` : `orijinalde satır ${lineRange(change.oFrom, change.oTo)} silindi`;
      const show = el("button", {type: "button", class: "ghost small", text: "Göster",
                                 "aria-label": `Değişiklik ${i + 1}: kodda göster`});
      show.addEventListener("click", () => reveal && reveal(i));
      return el("li", {class: "hunk-item"},
        el("label", null, box, el("span", null, `Değişiklik ${i + 1} · ${where} `,
          el("span", {class: "good-text", text: `+${added}`}), " ", el("span", {class: "bad-text", text: `−${removed}`}))),
        el("code", {class: "hunk-first", text: first.trim().slice(0, 80) || " "}),
        show);
    }));
  }

  function set(i, value) {
    accepted[i] = value;
    update();
  }

  function update() {
    const taken = accepted.filter(Boolean).length;
    count.textContent = `${taken} / ${changes.length} değişiklik kabul`;
    warning.hidden = taken === changes.length;
    list.querySelectorAll("input[type=checkbox]").forEach((box, i) => {
      box.checked = accepted[i];
      box.closest("li").classList.toggle("is-rejected", !accepted[i]);
    });
    paint(accepted);
  }

  acceptAll.addEventListener("click", () => {
    accepted = accepted.map(() => true);
    update();
  });
  rejectAll.addEventListener("click", () => {
    accepted = accepted.map(() => false);
    update();
  });
  download.addEventListener("click", () => {
    if (!merge) return;
    const text = merge(accepted);
    if (text === null) return; // checked in offer(); never a half-merged file
    saveFile(name, crlf ? text.replace(/\n/g, "\r\n") : text);
  });

  return {
    node,
    disable,
    /** Monaco: the diff editor's line changes; buttons in the new text above every change, rejected lines struck. */
    useMonaco(editor) {
      const oldLines = plain(original).split("\n"), newLines = plain(modified).split("\n");
      const left = editor.getOriginalEditor(), right = editor.getModifiedEditor();
      const struck = right.createDecorationsCollection(), kept = left.createDecorationsCollection();
      const {ABOVE, BELOW} = window.monaco.editor.ContentWidgetPositionPreference;
      let zones = [], widgets = [], zoneButtons = [], shown = "";
      const load = () => {
        const lineChanges = editor.getLineChanges();
        if (!lineChanges) return; // not computed yet
        const found = lineChanges.map(fromLineChange).sort((a, b) => a.oFrom - b.oFrom);
        const key = JSON.stringify(found);
        if (key === shown) return; // the same diff again (an option changed)
        shown = key;
        // An empty view zone makes room above every change (the diff editor keeps both sides aligned with it); the
        // buttons are a content widget on that room, because Monaco's text layer lies above view zones and takes
        // their clicks. The list above is the keyboard's way.
        right.changeViewZones((zone) => {
          for (const id of zones) zone.removeZone(id);
          zones = found.map((change) => zone.addZone({afterLineNumber: change.mFrom, heightInPx: 28, domNode: el("div")}));
        });
        for (const widget of widgets) right.removeContentWidget(widget);
        const lastLine = right.getModel().getLineCount();
        zoneButtons = [];
        widgets = found.map((change, i) => {
          const take = el("button", {type: "button", class: "zone-button take", text: "✓ Kabul", tabindex: "-1"});
          const drop = el("button", {type: "button", class: "zone-button drop", text: "✗ Reddet", tabindex: "-1"});
          take.addEventListener("click", () => set(i, true));
          drop.addEventListener("click", () => set(i, false));
          zoneButtons.push({take, drop});
          const domNode = el("div", {class: "hunk-zone"}, el("span", {class: "zone-label", text: `Değişiklik ${i + 1}`}), take, drop);
          const below = change.mFrom + 1 > lastLine; // room after the last line: the widget goes below it
          const id = `hunk-widget-${++hunkWidgetCount}`;
          const widget = {
            getId: () => id,
            getDomNode: () => domNode,
            getPosition: () => ({position: {lineNumber: below ? Math.max(1, change.mFrom) : change.mFrom + 1, column: 1},
                                 preference: [below ? BELOW : ABOVE]}),
          };
          right.addContentWidget(widget);
          return widget;
        });
        offer(found, (choice) => mergeLines(oldLines, newLines, found, choice),
          (i) => {
            const change = found[i];
            right.revealLineInCenter(Math.max(1, change.mTo > change.mFrom ? change.mFrom + 1 : change.mFrom));
            if (change.oTo > change.oFrom) left.revealLineInCenter(change.oFrom + 1);
          },
          (choice) => {
            const range = (from, to) => ({startLineNumber: from + 1, startColumn: 1, endLineNumber: to, endColumn: 1});
            struck.set(found.flatMap((change, i) => choice[i] || change.mTo === change.mFrom ? []
              : [{range: range(change.mFrom, change.mTo), options: {isWholeLine: true, className: "hunk-rejected", inlineClassName: "hunk-rejected-text"}}]));
            kept.set(found.flatMap((change, i) => choice[i] || change.oTo === change.oFrom ? []
              : [{range: range(change.oFrom, change.oTo), options: {isWholeLine: true, className: "hunk-kept"}}]));
            zoneButtons.forEach(({take, drop}, i) => {
              take.setAttribute("aria-pressed", String(choice[i]));
              drop.setAttribute("aria-pressed", String(!choice[i]));
            });
          });
      };
      editor.onDidUpdateDiff(load);
      load();
    },
    /** The plain view: the hunks of the unified diff, with buttons on every hunk line. */
    useUnified(view, files) {
      if (original == null) return disable("orijinal kod bu sekmede yok");
      if (!files || files.length !== 1) return disable("fark okunamadı");
      const hunks = files[0].hunks;
      const heads = [...view.querySelectorAll(".ud-row.hunk")];
      if (heads.length !== hunks.length) return disable("fark okunamadı");
      const buttons = heads.map((row, i) => {
        const take = el("button", {type: "button", class: "zone-button take", text: "✓ Kabul"});
        const drop = el("button", {type: "button", class: "zone-button drop", text: "✗ Reddet"});
        take.addEventListener("click", () => set(i, true));
        drop.addEventListener("click", () => set(i, false));
        row.querySelector(".ud-src").append(el("span", {class: "ud-buttons"}, take, drop));
        return {take, drop};
      });
      const rowsOf = heads.map((row) => { // the rows of a hunk: up to the next hunk or file line
        const rows = [];
        for (let next = row.nextElementSibling; next && !next.matches(".hunk, .file"); next = next.nextElementSibling) rows.push(next);
        return rows;
      });
      // a hunk of the unified diff has old lines oldStart.. and new lines newStart.. (for the list's line numbers)
      const found = hunks.map((hunk) => {
        const oFrom = hunk.oldCount === 0 ? hunk.oldStart : hunk.oldStart - 1;
        const mFrom = hunk.newCount === 0 ? hunk.newStart : hunk.newStart - 1;
        return {oFrom, oTo: oFrom + hunk.oldCount, mFrom, mTo: mFrom + hunk.newCount};
      });
      offer(found, (choice) => mergeHunks(original, hunks, choice),
        (i) => heads[i].scrollIntoView({block: "center"}),
        (choice) => buttons.forEach(({take, drop}, i) => {
          take.setAttribute("aria-pressed", String(choice[i]));
          drop.setAttribute("aria-pressed", String(!choice[i]));
          for (const row of [heads[i], ...rowsOf[i]]) row.classList.toggle("is-rejected", !choice[i]);
        }));
    },
  };
}

function lineRange(from, to) {
  return to - from <= 1 ? String(from + 1) : `${from + 1}–${to}`;
}

/** Monaco's ILineChange as end-exclusive, 0-based ranges. An end line 0 means an empty side: the lines were inserted
    (or deleted) after the start line. */
function fromLineChange(change) {
  const side = (start, end) => (end === 0 ? [start, start] : [start - 1, end]);
  const [oFrom, oTo] = side(change.originalStartLineNumber, change.originalEndLineNumber);
  const [mFrom, mTo] = side(change.modifiedStartLineNumber, change.modifiedEndLineNumber);
  return {oFrom, oTo, mFrom, mTo};
}

/** The original lines with the accepted changes taken from the new lines (the lines of both texts split at "\n"). */
function mergeLines(oldLines, newLines, changes, choice) {
  const out = [];
  let position = 0;
  for (const [i, change] of changes.entries()) {
    if (change.oFrom < position) return null; // overlapping changes: not mergeable
    out.push(...oldLines.slice(position, change.oFrom));
    out.push(...(choice[i] ? newLines.slice(change.mFrom, change.mTo) : oldLines.slice(change.oFrom, change.oTo)));
    position = change.oTo;
  }
  out.push(...oldLines.slice(position));
  return out.join("\n");
}

/** The original with only the accepted hunks of a unified diff applied, or null on any mismatch. As applyPatch in
    app.js (lines keep their breaks; parseUnifiedDiff folds a "\ No newline" line into the line before it), but a
    rejected hunk keeps its old lines. */
function mergeHunks(original, hunks, choice) {
  const lines = linesWithBreaks(original.replace(/\r\n?/g, "\n"));
  const out = [];
  let position = 0;
  for (const [i, hunk] of hunks.entries()) {
    const start = hunk.oldCount === 0 ? hunk.oldStart : hunk.oldStart - 1;
    if (start < position || start > lines.length) return null;
    out.push(...lines.slice(position, start));
    position = start;
    for (const line of hunk.lines) {
      if (line.type === "\\") continue;
      if (line.type === "+") {
        if (choice[i]) out.push(line.text);
        continue;
      }
      if (lines[position] !== line.text) return null;
      if (line.type === " " || !choice[i]) out.push(line.text);
      position++;
    }
  }
  out.push(...lines.slice(position));
  if (out.slice(0, -1).some((line) => !TRAILING_BREAK.test(line))) return null; // lines would run together
  return out.join("");
}

/** Downloads a text file made in the page (no server round trip). */
function saveFile(filename, text) {
  const url = URL.createObjectURL(new Blob([text], {type: "text/x-python;charset=utf-8"}));
  const link = el("a", {href: url, download: filename, hidden: true});
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}
