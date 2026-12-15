/* 工商時報投資新聞儀表板：讀 dashboard/data/ 的靜態檔，在瀏覽器裡顯示與搜尋。 */
(() => {
  "use strict";
  const DATA = "data/";
  const PAGE_SIZE = 50;
  const $ = (id) => document.getElementById(id);

  const state = {
    latest: null,          // latest.json
    dates: [],             // [{date,count,unassigned}]
    months: [],            // ["2026-07", ...]
    sections: {},          // 版號 -> 版名
    shards: new Map(),     // "YYYY-MM" -> Promise<articles[]>
    day: null,             // date shown in day view
    results: [], shown: 0,
    seq: 0,                // 每次換頁或查詢加一，只有最新一次可以更新畫面
    lookup: null,          // Promise<{stocks, etfs, names}>，股票與 ETF 對照表
  };
  const isCurrent = (tok) => tok === state.seq;

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  async function getJSON(path) {
    const res = await fetch(DATA + path, { cache: "no-cache" });
    if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
    return res.json();
  }

  function shard(month) {
    if (!state.shards.has(month)) {
      const p = getJSON(`index/${month}.json`).then((d) => d.articles);
      // 讀取失敗時移除快取，下次查詢會重新請求
      p.catch(() => { if (state.shards.get(month) === p) state.shards.delete(month); });
      state.shards.set(month, p);
    }
    return state.shards.get(month);
  }

  const pageKey = (p) => {
    const m = /^([A-Z]+)(\d+)$/.exec(p || "");
    return m ? [m[1], Number(m[2])] : ["ZZZ", 0];
  };
  const byPage = (a, b) => {
    const x = pageKey(a), y = pageKey(b);
    return x[0] < y[0] ? -1 : x[0] > y[0] ? 1 : x[1] - y[1];
  };
  const pageLabel = (p) => (p ? (state.sections[p] ? `${p} ${state.sections[p]}` : p) : "未分版");

  function flagTag(a) {
    if (a.f === "inferred") return '<span class="tag warn" title="依前後新聞推測的版面">推測分版</span>';
    if (a.f === "unassigned") return '<span class="tag warn">未分版</span>';
    return "";
  }
  function codeTags(a) {
    return (a.c || []).map((c) => `<button type="button" class="tag code" data-q="${esc(c)}">${esc(c)}</button>`).join("");
  }
  const link = (a, html) => a.u
    ? `<a href="${esc(a.u)}" target="_blank" rel="noopener noreferrer">${html}</a>`
    : html;

  /* ---------- 股票與 ETF 對照表 ---------- */

  // securities.json 由 tools/build_securities.py 產生；沒有這個檔時搜尋照舊，只是不會展開代號與簡稱。
  function lookup() {
    if (!state.lookup) {
      const opt = (path) => fetch(path, { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).catch(() => null);
      state.lookup = Promise.all([opt(DATA + "securities.json"), opt("aliases.json")]).then(([sec, al]) => {
        const all = [...((sec && sec.stocks) || []), ...((sec && sec.etfs) || []).map((e) => ({ ...e, etf: true }))];
        const byCode = new Map(all.map((x) => [x.c, x]));
        const names = {};
        for (const [k, v] of Object.entries((al && al.names) || {})) names[k.toLowerCase()] = String(v);
        return { all, byCode, names, etfs: all.filter((x) => x.etf) };
      });
    }
    return state.lookup;
  }

  // 一個搜尋詞對到哪些證券：代號、自訂別名、簡稱開頭、全名包含（三字以上）
  function matchSecurities(t, lk) {
    if (lk.byCode.has(t.toUpperCase())) return [lk.byCode.get(t.toUpperCase())];
    if (lk.names[t] && lk.byCode.has(lk.names[t])) return [lk.byCode.get(lk.names[t])];
    if (t.length < 2) return [];
    const exact = lk.all.filter((x) => x.n.toLowerCase() === t);
    if (exact.length) return exact;
    const hits = lk.all.filter((x) => x.n.toLowerCase().startsWith(t) || (t.length >= 3 && x.f.toLowerCase().includes(t)));
    return hits.length <= 3 ? hits : [];   // 對到太多檔就不展開，避免「台灣」這類詞把搜尋放得太寬
  }

  // 搜尋「元大」「國泰投信」這類詞時，列出該投信的 ETF
  function matchIssuer(terms, lk) {
    for (const raw of terms) {
      const t = raw.replace(/投信$/, "");
      if (t.length < 2) continue;
      const list = lk.etfs.filter((e) => e.i && (e.i === t || e.i.startsWith(t)));
      if (list.length) return { name: list[0].i, list };
    }
    return null;
  }

  function renderLookup(expanded, issuer) {
    const chips = (xs) => xs.map((x) =>
      `<button type="button" class="tag code" data-q="${esc(x.c)}">${esc(x.c)} ${esc(x.n)}</button>`).join("");
    let html = "";
    const secs = expanded.flatMap((e) => e.secs);
    if (secs.length) html += `<p class="lookup-row">對應代號：${chips(secs)}<span class="muted">搜尋時代號與簡稱一起比對</span></p>`;
    if (issuer) html += `<p class="lookup-row">${esc(issuer.name)}投信 ETF（${issuer.list.length} 檔）：${chips(issuer.list)}</p>`;
    $("lookup").innerHTML = html;
    $("lookup").hidden = !html;
  }

  /* ---------- 單日檢視 ---------- */

  async function articlesFor(date) {
    const all = await shard(date.slice(0, 7));
    return all.filter((a) => a.d === date);
  }

  async function showDay(date, tok) {
    state.day = date;
    $("search-view").hidden = true;
    $("day-view").hidden = false;
    $("day-picker").value = date;
    const i = state.dates.findIndex((d) => d.date === date);
    $("prev-day").disabled = i <= 0;
    $("next-day").disabled = i < 0 || i >= state.dates.length - 1;

    let groups;   // [{page,total,articles}]
    let total, unassignedList = [];
    if (state.latest && date === state.latest.date) {
      groups = state.latest.pages;
      total = state.latest.total;
      renderDay(date, groups, total, state.latest.unassigned, null);
      // 展開與未分版需要完整資料，背景載入
      articlesFor(date).then((arts) => {
        if (!isCurrent(tok)) return;
        unassignedList = arts.filter((a) => !a.p);
        renderUnassigned(unassignedList);
        state.fullDay = arts;
      }).catch((e) => { if (isCurrent(tok)) showError(e); });
      return;
    }
    const arts = await articlesFor(date);
    if (!isCurrent(tok)) return;
    state.fullDay = arts;
    const map = new Map();
    for (const a of arts) {
      if (!a.p) { unassignedList.push(a); continue; }
      if (!map.has(a.p)) map.set(a.p, []);
      map.get(a.p).push(a);
    }
    const head = state.latest ? state.latest.headline_page : "A1";
    const topN = state.latest ? state.latest.top_n : 3;
    groups = [...map.keys()].sort(byPage).map((p) => ({
      page: p, total: map.get(p).length,
      articles: p === head ? map.get(p) : map.get(p).slice(0, topN),
    }));
    renderDay(date, groups, arts.length, unassignedList.length, unassignedList);
  }

  function renderDay(date, groups, total, unassigned, unassignedList) {
    const head = state.latest ? state.latest.headline_page : "A1";
    const headline = groups.find((g) => g.page === head);
    const others = groups.filter((g) => g.page !== head);
    $("kpis").innerHTML = [
      [date, "報紙日期"],
      [total, `當日新聞（已分版 ${total - unassigned}＋未分版 ${unassigned}）`],
      [groups.length, "版面數"],
      [unassigned, "未分版則數"],
    ].map(([n, l]) => `<div class="kpi"><b>${esc(n)}</b><span>${esc(l)}</span></div>`).join("");

    $("headline-page").textContent = pageLabel(head);
    $("headlines").innerHTML = headline
      ? headline.articles.map((a) => `
        <article class="card">
          ${flagTag(a)}${codeTags(a)}
          <h3>${link(a, esc(a.t))}</h3>
          <p>${esc(a.m)}</p>
        </article>`).join("")
      : '<p class="muted">當日沒有頭版新聞資料。</p>';

    $("pages").innerHTML = others.map((g) => `
      <article class="card" data-page="${esc(g.page)}">
        <div class="page-head"><b>${esc(pageLabel(g.page))}</b><span>${g.total} 則</span></div>
        <div class="items">${g.articles.map(itemHTML).join("")}</div>
        ${g.total > g.articles.length
          ? `<button type="button" class="expand" data-page="${esc(g.page)}">展開全部 ${g.total} 則</button>` : ""}
      </article>`).join("");

    if (unassignedList) renderUnassigned(unassignedList);
    else $("unassigned").innerHTML = "";
  }

  const itemHTML = (a) => `
    <div class="item">${flagTag(a)}${link(a, esc(a.t))} ${codeTags(a)}</div>`;

  function renderUnassigned(list) {
    $("unassigned").innerHTML = list.length ? `
      <h2 class="sec-title">未分版新聞 <small>原始資料沒有版號，${list.length} 則</small></h2>
      <div class="card">${list.map(itemHTML).join("")}</div>` : "";
  }

  async function expand(page, btn) {
    btn.disabled = true;
    const arts = state.fullDay && state.fullDay[0] && state.fullDay[0].d === state.day
      ? state.fullDay : await articlesFor(state.day);
    const card = btn.closest("article[data-page]");
    card.querySelector(".items").innerHTML = arts.filter((a) => a.p === page).map(itemHTML).join("");
    btn.remove();
  }

  /* ---------- 搜尋 ---------- */

  function readHash() {
    const p = new URLSearchParams(location.hash.slice(1));
    return { q: p.get("q") || "", from: p.get("from") || "", to: p.get("to") || "",
      page: p.get("page") || "", date: p.get("date") || "" };
  }

  function writeHash(obj) {
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(obj)) if (v) p.set(k, v);
    const h = p.toString();
    if (("#" + h) !== location.hash) location.hash = h;
    else route();
  }

  // 在原始文字上用一個 regex 切段，再逐段跳脫，避免關鍵字比對到標籤或 &amp; 這類字元
  function highlight(text, terms) {
    const src = String(text ?? "");
    const parts = [...new Set(terms.filter(Boolean))]
      .sort((x, y) => y.length - x.length)
      .map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    if (!parts.length) return esc(src);
    const re = new RegExp(parts.join("|"), "gi");
    let html = "", last = 0;
    for (const m of src.matchAll(re)) {
      if (!m[0]) continue;
      html += esc(src.slice(last, m.index)) + `<mark>${esc(m[0])}</mark>`;
      last = m.index + m[0].length;
    }
    return html + esc(src.slice(last));
  }

  async function runSearch({ q, from, to, page }, tok) {
    $("day-view").hidden = true;
    $("search-view").hidden = false;
    $("q").value = q; $("from").value = from; $("to").value = to; $("page-filter").value = page;
    const terms = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    $("search-title").textContent = q ? `「${q}」的搜尋結果` : "篩選結果";
    $("results").innerHTML = "";
    $("more").hidden = true;
    $("lookup").hidden = true;

    // 每個搜尋詞展開成「詞本身＋對到的代號＋簡稱」，文章只要含其中任一個就算符合這個詞
    const lk = await lookup();
    if (!isCurrent(tok)) return;
    const expanded = terms.map((t) => {
      const secs = matchSecurities(t, lk);
      const alts = new Set([t]);
      for (const x of secs) { alts.add(x.c.toLowerCase()); if (x.n) alts.add(x.n.toLowerCase()); }
      return { t, secs, alts: [...alts] };
    });
    const hlTerms = expanded.flatMap((e) => e.alts);
    renderLookup(expanded, matchIssuer(terms, lk));

    const months = state.months.filter((m) =>
      (!from || m >= from.slice(0, 7)) && (!to || m <= to.slice(0, 7))).reverse();
    const results = [];   // 這次查詢自己的結果，不和其他查詢共用
    state.results = results;
    state.terms = hlTerms;
    let loaded = 0;
    $("search-status").textContent = `搜尋中…（0 / ${months.length} 個月）`;

    for (const m of months) {
      const arts = await shard(m);
      if (!isCurrent(tok)) return;
      for (const a of arts) {
        if (from && a.d < from) continue;
        if (to && a.d > to) continue;
        if (page && (a.p || "未分版") !== page) continue;
        const hay = (a.t + " " + a.m + " " + (a.c || []).join(" ")).toLowerCase();
        if (expanded.every((e) => e.alts.some((t) => hay.includes(t)))) results.push(a);
      }
      loaded++;
      results.sort((x, y) => (x.d < y.d ? 1 : x.d > y.d ? -1 : byPage(x.p, y.p)));
      state.shown = 0;
      $("results").innerHTML = "";
      showMore(hlTerms);
      $("search-status").textContent = loaded < months.length
        ? `已找到 ${results.length} 則，繼續搜尋中…（${loaded} / ${months.length} 個月）`
        : `共 ${results.length} 則，依日期由新到舊排列。`;
    }
  }

  function showMore(terms = state.terms || []) {
    const next = state.results.slice(state.shown, state.shown + PAGE_SIZE);
    $("results").insertAdjacentHTML("beforeend", next.map((a) => `
      <div class="result">
        <div class="meta"><a href="#date=${a.d}">${a.d}</a><br>${esc(pageLabel(a.p))}</div>
        <div>
          <h3>${link(a, highlight(a.t, terms))}</h3>
          <p>${highlight(a.m, terms)}</p>
          <div>${flagTag(a)}${codeTags(a)}</div>
        </div>
      </div>`).join(""));
    state.shown += next.length;
    $("more").hidden = state.shown >= state.results.length;
  }

  /* ---------- 路由與事件 ---------- */

  async function route() {
    const h = readHash();
    const tok = ++state.seq;
    $("error").hidden = true;
    try {
      if (h.q || h.from || h.to || h.page) await runSearch(h, tok);
      else await showDay(state.dates.some((d) => d.date === h.date) ? h.date : state.latest.date, tok);
      if (isCurrent(tok)) window.scrollTo(0, 0);
    } catch (e) { if (isCurrent(tok)) showError(e); }
  }

  function showError(e) {
    console.error(e);
    $("error").hidden = false;
    $("error").textContent = `資料載入失敗：${e.message}`;
  }

  function bind() {
    $("search-form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      writeHash({ q: $("q").value.trim(), from: $("from").value, to: $("to").value, page: $("page-filter").value });
    });
    for (const id of ["from", "to", "page-filter"]) {
      $(id).addEventListener("change", () => {
        if (!$("search-view").hidden || $("q").value.trim()) $("search-form").requestSubmit();
      });
    }
    $("day-picker").addEventListener("change", () => {
      const v = $("day-picker").value;
      const pick = state.dates.find((d) => d.date >= v) || state.dates[state.dates.length - 1];
      writeHash({ date: pick.date });
    });
    const step = (n) => {
      const i = state.dates.findIndex((d) => d.date === state.day);
      const d = state.dates[i + n];
      if (d) writeHash({ date: d.date });
    };
    $("prev-day").addEventListener("click", () => step(-1));
    $("next-day").addEventListener("click", () => step(1));
    $("back-to-day").addEventListener("click", () => writeHash({}));
    $("home-link").addEventListener("click", (ev) => { ev.preventDefault(); $("q").value = ""; writeHash({}); });
    $("more").addEventListener("click", () => showMore());
    document.addEventListener("click", (ev) => {
      const code = ev.target.closest(".tag.code");
      if (code) { ev.preventDefault(); writeHash({ q: code.dataset.q }); return; }
      const ex = ev.target.closest(".expand");
      if (ex) expand(ex.dataset.page, ex).catch(showError);
    });
    window.addEventListener("hashchange", route);
  }

  async function init() {
    bind();
    try {
      const [latest, dates, sections] = await Promise.all([
        getJSON("latest.json"), getJSON("dates.json"),
        fetch("sections.json", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : {})).catch(() => ({})),
      ]);
      state.latest = latest;
      state.dates = dates.dates;
      state.months = dates.months;
      state.sections = sections;
      const first = state.dates[0].date, last = state.dates[state.dates.length - 1].date;
      for (const id of ["from", "to", "day-picker"]) { $(id).min = first; $(id).max = last; }
      const pages = Object.keys(sections).filter((k) => /^[A-Z]+\d+$/.test(k)).sort(byPage);
      $("page-filter").insertAdjacentHTML("beforeend",
        pages.map((p) => `<option value="${p}">${esc(pageLabel(p))}</option>`).join("") +
        '<option value="未分版">未分版</option>');
      $("generated").textContent = `資料更新：${latest.date}`;
      await route();
    } catch (e) { showError(e); }
  }

  init();
})();
