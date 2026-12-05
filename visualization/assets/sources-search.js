/* Sources page: match a registry card and complete its name.
   Loaded by visualization/sources.html. Also required from the node test. */
(function (root, factory) {
    var api = factory();
    if (typeof module !== "undefined" && module.exports) module.exports = api;
    root.CaseLinkerSourceSearch = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
    function keysFor(source, rules) {
        var name = String(source && source.name || "");
        var list = rules || [];
        for (var i = 0; i < list.length; i++) {
            var part = list[i][0];
            if (part && name.indexOf(part) !== -1) return list[i][1] || [];
        }
        return [];
    }

    function hostOf(source) {
        try {
            return new URL(source.url).hostname.replace(/^www\./, "");
        } catch (e) {
            return "";
        }
    }

    /* 0 is the closest match. null means the card is not a match. */
    function rank(source, query, rules) {
        var q = String(query || "").trim().toLowerCase();
        if (!q) return 0;
        var name = String(source && source.name || "").toLowerCase();
        var keys = keysFor(source, rules).map(function (k) { return String(k).toLowerCase(); });
        var host = hostOf(source).toLowerCase();
        var desc = String(source && source.description || "").toLowerCase();
        if (keys.some(function (k) { return k === q; })) return 0;
        if (name.indexOf(q) === 0) return 1;
        if (keys.some(function (k) { return k.indexOf(q) === 0; })) return 2;
        if (name.indexOf(q) !== -1) return 3;
        if (keys.some(function (k) { return k.indexOf(q) !== -1; })) return 4;
        if (host.indexOf(q) !== -1) return 5;
        if (desc.indexOf(q) !== -1) return 6;
        return null;
    }

    /* Gray remainder drawn after the text already in the field. Tab sets the field to fill. */
    function completion(source, query) {
        var typed = String(query || "");
        var q = typed.trim().toLowerCase();
        if (!source || !q) return null;
        var name = String(source.name || "");
        if (!name || name.toLowerCase() === q) return null;
        if (name.toLowerCase().indexOf(typed.toLowerCase()) === 0) {
            return { fill: name, typed: typed, rest: name.slice(typed.length) };
        }
        return { fill: name, typed: typed, rest: "  " + name };
    }

    return { keysFor: keysFor, hostOf: hostOf, rank: rank, completion: completion };
});
