/* Portal network recorder (inject with Page.addScriptToEvaluateOnNewDocument).
 *
 * Wraps XMLHttpRequest + fetch on mygpi.ge pages and appends one entry per
 * request to localStorage['__net'] (survives full page reloads).
 *  - Authorization / Cookie headers and bearer tokens are NEVER stored.
 *  - FormData bodies are stored as field names + file names/sizes only.
 *  - Response bodies are truncated (RESP_MAX chars).
 *  - BLOCK: requests whose "METHOD path" matches a pattern are recorded and
 *    then NOT sent (xhr.abort() / rejected fetch), so a write can be observed
 *    without changing anything on the server.
 * Config is read from localStorage['__net_cfg'] = {"block": ["POST /api/compensation"]}
 * (anchored regexes; the portal's API paths are prefixed with /api).
 */
(function () {
  if (window.__netInstalled) return;
  window.__netInstalled = true;
  var RESP_MAX = 6000, BODY_MAX = 40000;
  function cfg() { try { return JSON.parse(localStorage.getItem('__net_cfg') || '{}'); } catch (e) { return {}; } }
  function log(entry) {
    try {
      var a = JSON.parse(localStorage.getItem('__net') || '[]');
      a.push(entry);
      localStorage.setItem('__net', JSON.stringify(a));
    } catch (e) {}
  }
  function path(u) { try { var x = new URL(u, location.href); return x.pathname + x.search; } catch (e) { return String(u); } }
  function interesting(u) { return /mgapi\.mygpi\.ge|\/api\//.test(String(u)); }
  function blocked(method, u) {
    // Patterns are anchored regexes over "METHOD /full/path" (no query), e.g.
    // "POST /api/compensation" matches only that exact endpoint, not sub-paths.
    var key = method.toUpperCase() + ' ' + path(u).split('?')[0];
    return (cfg().block || []).some(function (p) { try { return new RegExp('^' + p + '$').test(key); } catch (e) { return false; } });
  }
  function describeBody(b) {
    if (b == null) return null;
    if (typeof b === 'string') return b.length > BODY_MAX ? b.slice(0, BODY_MAX) + '…[truncated]' : b;
    if (typeof FormData !== 'undefined' && b instanceof FormData) {
      var out = [];
      b.forEach(function (v, k) {
        out.push(v instanceof File ? { field: k, file: v.name, size: v.size, type: v.type } : { field: k, value: String(v).slice(0, 200) });
      });
      return { formData: out };
    }
    return '[' + Object.prototype.toString.call(b) + ']';
  }
  var HDR_DROP = /^(authorization|cookie)$/i;

  var X = XMLHttpRequest.prototype, open = X.open, send = X.send, setH = X.setRequestHeader;
  X.open = function (m, u) { this.__r = { t: Date.now(), method: m, url: String(u), path: path(u), headers: {} }; return open.apply(this, arguments); };
  X.setRequestHeader = function (k, v) { if (this.__r && !HDR_DROP.test(k)) this.__r.headers[k] = v; return setH.apply(this, arguments); };
  X.send = function (body) {
    var r = this.__r;
    if (!r || !interesting(r.url)) return send.apply(this, arguments);
    r.body = describeBody(body);
    if (blocked(r.method, r.url)) {
      r.blocked = true; r.status = null; log(r);
      var self = this;
      setTimeout(function () { try { self.abort(); } catch (e) {} }, 0);
      return;
    }
    this.addEventListener('loadend', function () {
      r.status = this.status;
      try { var t = this.responseType === '' || this.responseType === 'text' ? this.responseText : '[' + this.responseType + ']'; r.response = (t || '').slice(0, RESP_MAX); } catch (e) {}
      log(r);
    });
    return send.apply(this, arguments);
  };

  if (window.fetch) {
    var f = window.fetch;
    window.fetch = function (input, init) {
      var u = typeof input === 'string' ? input : input.url, m = (init && init.method) || (input && input.method) || 'GET';
      if (!interesting(u)) return f.apply(this, arguments);
      var r = { t: Date.now(), method: m, url: String(u), path: path(u), body: describeBody(init && init.body) };
      if (blocked(m, u)) { r.blocked = true; log(r); return Promise.reject(new TypeError('blocked by net_recorder')); }
      return f.apply(this, arguments).then(function (resp) {
        r.status = resp.status;
        resp.clone().text().then(function (t) { r.response = t.slice(0, RESP_MAX); log(r); }, function () { log(r); });
        return resp;
      });
    };
  }
})();
