/* Search page: write a cohort's public case summaries as a CSV file.
   Loaded by visualization/search.html. Also required from the node test. */
(function (root, factory) {
    var api = factory();
    if (typeof module !== "undefined" && module.exports) module.exports = api;
    root.CaseLinkerCohortCsv = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
    var BATCH = 500; // the most ids /api/cases-summaries-by-ids takes
    var CASE_PAGE = "https://w3id.org/caselinker/resource/case/";
    var COLUMNS = [
        ["case_id", "id"],
        ["source", "source"],
        ["date_start", "date_start"],
        ["date_end", "date_end"],
        ["platforms", "platforms_used"],
        ["topics", "case_topics"],
        ["severity", "severity_indicators"],
        ["investigation_types", "investigation_types"],
        ["relationship_to_victim", "relationship_to_victim"],
        ["agencies", "agencies_involved"],
        ["source_url", "source_url"],
        ["case_page", null]
    ];

    function cell(value) {
        var text = Array.isArray(value) ? value.join(" | ") : String(value == null ? "" : value);
        if (/^[=+\-@\t\r]/.test(text)) text = "'" + text; // or a spreadsheet runs it as a formula
        return /[",\r\n]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
    }

    function toCsv(summaries) {
        var rows = summaries.map(function (s) {
            return COLUMNS.map(function (c) {
                return cell(c[1] ? s[c[1]] : CASE_PAGE + s.id);
            }).join(",");
        });
        var head = COLUMNS.map(function (c) { return c[0]; }).join(",");
        return "\ufeff" + [head].concat(rows).join("\r\n") + "\r\n"; // Excel needs the mark to read UTF-8
    }

    /* One summary per id, in the order of ids. Throws when a case is missing, so a file is never short. */
    async function summariesFor(ids, post, onProgress) {
        var byId = new Map();
        for (var i = 0; i < ids.length; i += BATCH) {
            if (onProgress) onProgress(i, ids.length);
            var data = await post(ids.slice(i, i + BATCH));
            (data.summaries || []).forEach(function (s) { byId.set(s.id, s); });
        }
        return ids.map(function (id) {
            if (!byId.has(id)) throw new Error("No summary for " + id);
            return byId.get(id);
        });
    }

    /* "Matching cases" with Snapchat picked: caselinker-matching-cases-snapchat-534.csv */
    function fileName(label, picked, count) {
        var slug = [label].concat(picked).join(" ").toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 80).replace(/^-+|-+$/g, "");
        return "caselinker-" + (slug || "cohort") + "-" + count + ".csv";
    }

    return { toCsv: toCsv, summariesFor: summariesFor, fileName: fileName };
});
