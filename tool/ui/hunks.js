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
  tested: {default: "Karar vermediğiniz değişiklik kabul sayılır: hepsi kabul edilmiş hal, testlerden ve imza kontrolünden geçen haldir.",
           warning: "Bu seçim test edilmedi. Yalnızca hepsi kabul edilmiş hal testlerden geçti."},
  untested: {default: "Karar vermediğiniz değişiklik kabul sayılır. Test koşulmadı; hepsi kabul edilmiş hal yalnızca imza kontrolünden geçti.",
             warning: "Bu seçim hiç kontrol edilmedi. Yalnızca hepsi kabul edilmiş hal imza kontrolünden geçti."},
};
const DECISION_TEXT = {true: "kabul edildi", false: "reddedildi"};

/** The controls of one diff. renderDiff (app.js) calls exactly one of useMonaco, useUnified or disable. tested:
    whether a generated test ran on the accepted code (app.js, testsRan).

    As in Cursor (16 December, the user's request): every change starts undecided, with ✓ Kabul / ✗ Reddet above
    it; a decided change shows its decision and "Geri al" instead of the two buttons. An undecided change counts
    as accepted (the default file is the one the stopper tested). The "sonra" side shows the file as chosen: a
    rejected change shows its old lines there, as in the download. */
function hunkPicker(file, original, modified, tested) {
  const texts = tested ? PICK_TEXT.tested : PICK_TEXT.untested;
  const name = String(file || "main.py").split("/").pop();
  const plain = (text) => text.replace(/\r\n?/g, "\n");
  const crlf = typeof original === "string" && original.includes("\r\n"); // the download keeps the original's line ends
  // decided[i]: undefined (undecided), true (accepted) or false (rejected); choice(): what the file takes
  let changes = [], decided = [], merge = null, reveal = null, paint = () => {};
  const choice = () => decided.map((value) => value !== false);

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

  function pressed(button, on, text, done) {
    button.disabled = on;
    button.classList.toggle("is-pressed", on);
    button.setAttribute("aria-pressed", String(on));
    button.textContent = on ? done : text;
  }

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
    decided = found.map(() => undefined);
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
        el("span", {class: "hunk-state"}),
        show);
    }));
  }

  /** value: true, false, or undefined (undecided again: "Geri al"). */
  function set(i, value) {
    decided[i] = value;
    update(i);
  }

  /** at: the change the user acted on (the code view keeps it where it was on the screen). */
  function update(at) {
    const taken = decided.filter((value) => value === true).length;
    const dropped = decided.filter((value) => value === false).length;
    const open = changes.length - taken - dropped;
    count.textContent = [`${changes.length} değişiklik`, `${taken} kabul`, `${dropped} red`, open && `${open} karar bekliyor`]
      .filter(Boolean).join(" · ");
    warning.hidden = dropped === 0;
    // all accepted (or rejected): the button stays pressed and says so, as the user asked (16 December)
    pressed(acceptAll, taken === changes.length, "Tümünü kabul et", "✓ Tümü kabul edildi");
    pressed(rejectAll, dropped === changes.length, "Tümünü reddet", "✗ Tümü reddedildi");
    list.querySelectorAll("li").forEach((item, i) => {
      item.querySelector("input[type=checkbox]").checked = decided[i] !== false;
      item.classList.toggle("is-rejected", decided[i] === false);
      item.querySelector(".hunk-state").textContent = decided[i] === undefined ? "" : DECISION_TEXT[decided[i]];
    });
    paint(decided, at);
  }

  /** The controls above one change: undecided, ✓ Kabul and ✗ Reddet; decided, the decision and "Geri al". */
  function controls(i, value, focusable) {
    const button = (cls, text, to) => {
      const b = el("button", {type: "button", class: `zone-button ${cls}`, text});
      if (!focusable) b.tabIndex = -1; // in Monaco the list above is the keyboard's way
      b.addEventListener("click", () => set(i, to));
      return b;
    };
    const label = el("span", {class: "zone-label", text: `Değişiklik ${i + 1}`});
    if (value === undefined) return [label, button("take", "✓ Kabul", true), button("drop", "✗ Reddet", false)];
    return [label, el("span", {class: `zone-state ${value ? "good-text" : "bad-text"}`, text: DECISION_TEXT[value]}),
            button("undo", "↶ Geri al", undefined)];
  }

  acceptAll.addEventListener("click", () => {
    decided = decided.map(() => true);
    update();
    toast(`${changes.length} değişikliğin hepsi kabul edildi.`);
  });
  rejectAll.addEventListener("click", () => {
    decided = decided.map(() => false);
    update();
    toast(`${changes.length} değişikliğin hepsi reddedildi; dosya orijinal haliyle kalır.`);
  });
  download.addEventListener("click", () => {
    if (!merge) return;
    const text = merge(choice());
    if (text === null) return; // checked in offer(); never a half-merged file
    saveFile(name, crlf ? text.replace(/\n/g, "\r\n") : text);
  });

  return {
    node,
    disable,
    /** Monaco: the changes are those of the first diff (refactored text against the original). The right side then
        shows the file as chosen (a rejected change has its old lines there) and the diff shows only what is taken;
        the controls stand in an empty view zone above every change. */
    useMonaco(editor) {
      const oldLines = plain(original).split("\n"), newLines = plain(modified).split("\n");
      const left = editor.getOriginalEditor(), right = editor.getModifiedEditor();
      const {ABOVE, BELOW} = window.monaco.editor.ContentWidgetPositionPreference;
      let found = null, zones = [], widgets = [], spots = [], keep = null;
      const topOf = (spot) => right.getTopForLineNumber(Math.max(1, spot.start + (spot.length ? 1 : 0)));
      const restore = () => { // after the text or the diff's alignment changed: the change acted on stays in place
        if (!keep) return;
        right.setScrollTop(keep.at === undefined ? keep.top : topOf(spots[keep.at]) - keep.offset);
      };
      const place = (states) => {
        // An empty view zone makes room above every change (the diff editor keeps both sides aligned with it); the
        // buttons are a content widget on that room, because Monaco's text layer lies above view zones and takes
        // their clicks.
        right.changeViewZones((zone) => {
          for (const id of zones) zone.removeZone(id);
          // ordinal 0: before the zone of the deleted lines that the inline view (a narrow screen) puts after the same
          // line (Monaco's default ordinal is 10000), so the room and its buttons come first and never cover a deleted
          // line (#301, P4); the line numbers of both sides stay aligned.
          zones = spots.map((spot) => zone.addZone({afterLineNumber: spot.start, heightInPx: 28, domNode: el("div"),
                                                    ordinal: 0}));
        });
        for (const widget of widgets) right.removeContentWidget(widget);
        const lastLine = right.getModel().getLineCount();
        widgets = spots.map((spot, i) => {
          // Monaco sets display: block on the widget's own node, so the row of controls is a box inside it
          const domNode = el("div", null, el("div", {class: `hunk-zone${states[i] === undefined ? "" : " is-decided"}`}, controls(i, states[i], false)));
          // the room follows line spot.start: the widget goes right below that line, so it stands in the room and not
          // above the new lines (the inline view puts the deleted lines between the two); a change at the very top
          // has its room before line 1
          const below = spot.start >= 1 && spot.start <= lastLine;
          const id = `hunk-widget-${++hunkWidgetCount}`;
          const widget = {
            getId: () => id,
            getDomNode: () => domNode,
            getPosition: () => ({position: {lineNumber: below ? spot.start : 1, column: 1}, preference: [below ? BELOW : ABOVE]}),
          };
          right.addContentWidget(widget);
          return widget;
        });
      };
      const show = (states, at) => {
        keep = at === undefined ? {top: right.getScrollTop()} : {at, offset: topOf(spots[at]) - right.getScrollTop()};
        const merged = mergeLines(oldLines, newLines, found, states.map((value) => value !== false), true);
        spots = merged.spots;
        const model = right.getModel();
        if (model.getValue() !== merged.text) model.setValue(merged.text);
        place(states);
        restore();
      };
      const load = () => {
        if (found) { // the diff of the text as chosen: the changes stay those of the first diff
          restore();
          keep = null;
          return;
        }
        const lineChanges = editor.getLineChanges();
        if (!lineChanges) return; // not computed yet
        found = lineChanges.map(fromLineChange).sort((a, b) => a.oFrom - b.oFrom);
        spots = found.map((change) => ({start: change.mFrom, length: change.mTo - change.mFrom}));
        offer(found, (states) => mergeLines(oldLines, newLines, found, states),
          (i) => {
            keep = null;
            right.revealLineInCenter(Math.max(1, spots[i].start + 1));
            if (found[i].oTo > found[i].oFrom) left.revealLineInCenter(found[i].oFrom + 1);
          },
          show);
        keep = null; // app.js opens the view at the first change
      };
      editor.onDidUpdateDiff(load);
      load();
    },
    /** The plain view: the hunks of the unified diff, with the controls on every hunk line; a rejected hunk shows its
        old lines as unchanged ones and hides its new ones. */
    useUnified(view, files) {
      if (original == null) return disable("orijinal kod bu sekmede yok");
      if (!files || files.length !== 1) return disable("fark okunamadı");
      const hunks = files[0].hunks;
      const heads = [...view.querySelectorAll(".ud-row.hunk")];
      if (heads.length !== hunks.length) return disable("fark okunamadı");
      const boxes = heads.map((row) => {
        const box = el("span", {class: "ud-buttons"});
        row.querySelector(".ud-src").append(box);
        return box;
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
      offer(found, (states) => mergeHunks(original, hunks, states),
        (i) => heads[i].scrollIntoView({block: "center"}),
        (states) => boxes.forEach((box, i) => {
          box.replaceChildren(...controls(i, states[i], true));
          for (const row of rowsOf[i]) row.classList.toggle("is-rejected", states[i] === false);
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

/** The original lines with the accepted changes taken from the new lines (the lines of both texts split at "\n").
    withSpots: also where each change stands in the result ({start, length} in lines), for the code view. */
function mergeLines(oldLines, newLines, changes, choice, withSpots = false) {
  const out = [], spots = [];
  let position = 0;
  for (const [i, change] of changes.entries()) {
    if (change.oFrom < position) return withSpots ? {text: null, spots: []} : null; // overlapping changes: not mergeable
    out.push(...oldLines.slice(position, change.oFrom));
    const lines = choice[i] ? newLines.slice(change.mFrom, change.mTo) : oldLines.slice(change.oFrom, change.oTo);
    spots.push({start: out.length, length: lines.length});
    out.push(...lines);
    position = change.oTo;
  }
  out.push(...oldLines.slice(position));
  const text = out.join("\n");
  return withSpots ? {text, spots} : text;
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
