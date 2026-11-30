// Supplies to check: the lots of materials, bases and products that expire
// soon, from Hoard's `expiring-soon` endpoint, as a table, soonest first, with
// what is left of each, a lot already expired marked, and one on hold. Or,
// from its `sds-missing` endpoint, which answers `view` "sds", the materials
// whose safety data sheet is missing or due for review. Initiative runs this
// in its widget sandbox, which calls `render` and draws the scene it returns.

var WORDS = {
  en: {
    nothing: "Nothing expiring soon",
    lot: "Lot",
    item: "Item",
    expiresOn: "Expires on",
    left: "Left",
    onHold: "On hold",
    sheetsFine: "Every material that needs a safety data sheet has one",
    material: "Material",
    sheet: "Safety data sheet",
    missing: "Missing",
    due: "Due for review",
    revisedOn: "Revised on",
  },
};

function sheets(rows, words) {
  if (!rows.length) return { v: 1, scene: { kind: "empty", message: words.sheetsFine } };
  return {
    v: 1,
    scene: {
      kind: "table",
      columns: [
        { key: "material", label: words.material },
        { key: "sheet", label: words.sheet },
        { key: "revised_on", label: words.revisedOn },
      ],
      rows: rows.map(function (row) {
        var missing = row.problem === "missing";
        return {
          material: row.material,
          sheet: {
            value: missing ? words.missing : words.due,
            tone: missing ? "negative" : "warning",
          },
          revised_on: row.revised_on || "",
        };
      }),
    },
  };
}

function render(data, _config, context) {
  var words = WORDS[String((context && context.locale) || "en").split("-")[0]] || WORDS.en;
  var rows = (data && data.rows) || [];
  if (data && data.values && data.values.view === "sds") return sheets(rows, words);
  if (!rows.length) return { v: 1, scene: { kind: "empty", message: words.nothing } };
  return {
    v: 1,
    scene: {
      kind: "table",
      columns: [
        { key: "lot", label: words.lot },
        { key: "item", label: words.item },
        { key: "expires_on", label: words.expiresOn },
        { key: "left", label: words.left, align: "end", format: "plain" },
        { key: "on_hold", label: words.onHold },
      ],
      rows: rows.map(function (row) {
        return {
          lot: row.lot,
          item: row.unit ? row.item + " (" + row.unit + ")" : row.item,
          expires_on: { value: row.expires_on, tone: row.days_left <= 0 ? "negative" : "warning" },
          left: Number(row.left),
          on_hold: row.on_hold ? { value: true, tone: "warning" } : false,
        };
      }),
    },
  };
}
