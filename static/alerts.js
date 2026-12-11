/* Alerts, the page's side: the bell on the top bar opens the list (every market's alerts, what fired, the Telegram
   connection); the bell on a selected trend line's toolbar (or Alt+A) sets an alert on that line; "Speed" in the list
   sets one on the market trading unusually fast. The server watches them (alerts.py), also while this window is closed,
   and sends what fires to Telegram. A line with an alert shows a small bell at its right end.

   The list is fetched again whenever the server's alerts change (meta.alerts, a number every /live answer carries), and
   every few seconds while the dialog is open (the levels and speeds it shows move). Exposes window.DBCAlerts(app). */
(function(){
  'use strict';
  var $ = UI.$, esc = UI.esc, el = UI.el;
  var CONDS = [['cross', 'Crossing'], ['up', 'Crossing up'], ['down', 'Crossing down']];
  var REPEATS = [['once', 'Once'], ['bar', 'Once per bar']];
  var WINDOWS = [5, 15, 30, 60];
  var SPEED = {win: 15, k: 40};
  var BELL = '<svg viewBox="0 0 28 28"><g fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><path d="M14 5.5a5.5 5.5 0 0 0-5.5 5.5v4.2L6.5 18.5h15l-2-3.3V11A5.5 5.5 0 0 0 14 5.5z"/><path d="M11.8 21a2.3 2.3 0 0 0 4.4 0"/></g></svg>';
  var PEN = '<svg viewBox="0 0 28 28"><g fill="none" stroke="currentColor" stroke-width="1.4"><path d="M17.5 6.5l4 4L11 21H7v-4z"/></g></svg>';
  var X = '<svg viewBox="0 0 28 28"><path d="M9 9l10 10M19 9L9 19" stroke="currentColor" stroke-width="1.5"/></svg>';

  window.DBCAlerts = function(app){
    var st = {alerts: [], log: [], telegram: {}, background: true, rev: null};
    var panel = null, timer = null, fetching = null;

    function load(){
      if (fetching) return fetching;
      fetching = fetch('/alerts').then(function(r){ return r.ok ? r.json() : Promise.reject(new Error('HTTP ' + r.status)); }).then(function(j){
        fetching = null;
        if (!j || !Array.isArray(j.alerts)) return;
        st = j; topButton(); app.draw.refresh(); if (panel) panel.paint();
      }, function(){ fetching = null; });
      return fetching;
    }
    function send(body){                                         // a change, then the list as the server has it now
      return app.post('/alerts', body).then(function(j){ st.rev = null; return load().then(function(){ return j; }); });
    }
    function failed(e){ UI.dialog({title: 'Not saved', tabs: [{name: '', render: function(b){ b.classList.add('msg'); b.innerHTML = '<p>' + esc(e && e.message || String(e)) + '</p>'; }}], onOk: function(){}}).el.querySelector('.cancel').style.display = 'none'; }
    function topButton(){
      var on = st.alerts.filter(function(a){ return a.active; }).length, b = $('bAlert');
      b.classList.toggle('on', on > 0);
      b.title = 'Alerts (Alt+A)' + (on ? ': ' + on + ' on' : '') + (st.telegram.connected ? '' : ' · Telegram not connected');
    }
    function mine(d){ var mk = app.market(); return st.alerts.filter(function(a){ return a.kind === 'line' && a.market === mk && a.drawing === d.id; }); }

    // ------------------------------------------------------------ what a line is at now, as the chart draws it
    function levelNow(d){
      var L = app.barCount() - 1, p1 = d.points[0].p, p2 = d.points[1].p;
      if (p1 === p2) return p1;
      var l1 = app.timeToLogical(d.points[0].t), l2 = app.timeToLogical(d.points[1].t);
      if (l1 === null || l2 === null || l1 === l2) return null;
      var f = (L - l1) / (l2 - l1);
      return app.logScale() && p1 > 0 && p2 > 0 ? Math.exp(Math.log(p1) + (Math.log(p2) - Math.log(p1)) * f) : p1 + (p2 - p1) * f;
    }
    function setName(k){
      if (k.indexOf('d:') === 0) return app.fmtD(+k.slice(2)) + ' bars';
      if (k.indexOf('a:') === 0) return k.slice(2) + '/day bars';
      return k.slice(2) + ' bars';
    }

    // ------------------------------------------------------------ the dialogs' pieces
    function row(body, name, ctls, tip){
      var r = el('div', 'row'), c = el('div', 'ctl');
      r.appendChild(el('span', 'name', esc(name)));
      ctls.forEach(function(x){ c.appendChild(x); });
      if (tip) { var i = el('span', 'tip', 'ⓘ'); i.title = tip; c.appendChild(i); }
      r.appendChild(c); body.appendChild(r); return r;
    }
    function pick(opts, value){ var s = el('select', 'al-pick', opts.map(function(o){ return '<option value="' + o[0] + '">' + esc(o[1]) + '</option>'; }).join('')); s.value = String(value); return s; }
    function text(value, ph){ var i = el('input', 'txt'); i.type = 'text'; i.maxLength = 200; i.value = value || ''; i.placeholder = ph || ''; return i; }
    function info(body, html){ var r = el('div', 'row al-now'); r.innerHTML = html; body.appendChild(r); return r; }
    function noTelegram(body){                                   // the alert would fire into the log only: say so, with the way out
      if (st.telegram.connected) return;
      var b = el('button', 'btn', 'Connect Telegram'); b.onclick = function(){ openPanel(2); };
      row(body, 'Telegram', [b], 'Alerts go to Telegram. Until it is connected they only show in the log here.');
    }
    function okText(dlg, t){ dlg.el.querySelector('.ok').textContent = t; }

    // ------------------------------------------------------------ an alert on a line (a trend line, a level line)
    function openLine(d, a){
      if (!d || d.type !== 'trendline') return;
      a = a || mine(d)[0] || null;
      var key = a ? a.set : app.setKey(), log = a ? !!a.log : app.logScale();
      var cond = pick(CONDS, a ? a.cond : 'cross'), rep = pick(REPEATS, a ? a.repeat : 'once'), note = text(a && a.note, 'Message (optional)');
      var flat = d.points[0].p === d.points[1].p, lv = levelNow(d);
      var dlg = UI.dialog({title: a ? 'Edit alert' : 'Add alert', tabs: [{name: '', render: function(body){
        body.classList.add('msg');
        row(body, 'Condition', [cond]);
        row(body, 'Trigger', [rep], 'Once: the alert switches off when it fires. Once per bar: it fires at most once in each bar of ' + setName(key) + '.');
        row(body, 'Message', [note]);
        info(body, '<span class="name">' + (flat ? 'Level' : 'Line now') + '</span><span class="ctl"><b>' + (lv === null ? '–' : app.fmtP(lv)) + '</b>' +
             (flat ? '' : '<span class="mut">' + esc(setName(key)) + (log ? ', log' : '') + '</span>') + '</span>');
        noTelegram(body);
      }}],
      extra: a ? [{html: 'Delete', onClick: function(){ dlg.close(false); send({delete: a.id}).catch(failed); }}] : [],
      onOk: function(){
        var body = {kind: 'line', market: app.market(), drawing: d.id, set: key, log: log, cond: cond.value, repeat: rep.value, note: note.value.trim(), active: true};
        Promise.resolve(app.draw.flush()).catch(function(){}).then(function(){   // the server reads the line itself: save it first
          return send(a ? {update: Object.assign({id: a.id}, body)} : {add: body});
        }).catch(failed);
      }});
      okText(dlg, a ? 'Save' : 'Create');
      setTimeout(function(){ cond.focus(); }, 0);
    }

    // ------------------------------------------------------------ an alert on the market trading unusually fast
    function openSpeed(a){
      var key = a ? a.set : app.setKey(), mk = a ? a.market : app.market();
      var win = pick(WINDOWS.map(function(w){ return [w, w + ' min']; }), a ? a.win : SPEED.win);
      var k = el('input', 'num al-pick'); k.type = 'number'; k.min = 1.5; k.step = 'any'; k.value = a ? a.k : SPEED.k;
      var note = text(a && a.note, 'Message (optional)'), out = null, seq = 0, tmr = null;
      function preview(){
        var my = ++seq, kv = parseFloat(k.value);
        if (!(kv >= 1.5) || mk !== app.market()) { out.innerHTML = ''; return; }
        fetch('/alerts/preview?m=' + encodeURIComponent(mk) + '&win=' + win.value + '&k=' + kv + '&set=' + encodeURIComponent(key))
          .then(function(r){ return r.json(); }).then(function(j){
            if (my !== seq) return;
            if (j.error) { out.innerHTML = '<span class="name">Past year</span><span class="ctl mut">' + esc(j.error) + '</span>'; return; }
            var when = j.when.map(function(t){ return app.fmtT(t); }).reverse();
            out.innerHTML = '<span class="name">Past year</span><span class="ctl"><b>' + j.count + (j.count === 1 ? ' time' : ' times') + '</b>' +
              (j.bars ? '<span class="mut">≈ ' + (j.bars >= 10 ? Math.round(j.bars) : j.bars.toFixed(1)) + ' × ' + esc(app.fmtD(j.size)) + ' bars in ' + win.value + ' min</span>' : '') +
              '<span class="mut">now ' + j.now.toFixed(1) + '×</span></span>';
            out.title = j.count ? 'Would have fired (UTC):\n' + when.slice(0, 30).join('\n') : 'It would not have fired in the past year';
          }).catch(function(){ if (my === seq) out.innerHTML = ''; });
      }
      function later(){ clearTimeout(tmr); tmr = setTimeout(preview, 250); }
      win.onchange = later; k.oninput = later;
      var dlg = UI.dialog({title: (a ? 'Edit' : 'Add') + ' speed alert', tabs: [{name: '', render: function(body){
        body.classList.add('msg');
        row(body, 'Market', [el('b', null, esc(name(mk)))]);
        row(body, 'Window', [win], 'Dollars traded in this many minutes, against the median of the same stretch over the 30 days before.');
        row(body, 'Faster than', [k, el('span', 'mut', '× normal')],
            'It fires when trading runs this many times faster than normal: a crash, a squeeze. Then not again until it has stayed under that for an hour. On BTC, 40× over 15 minutes fired on 10 Oct 2025 and 19 Aug 2026, about five times a year.');
        row(body, 'Message', [note]);
        out = info(body, '');
        noTelegram(body);
        preview();
      }}],
      extra: a ? [{html: 'Delete', onClick: function(){ dlg.close(false); send({delete: a.id}).catch(failed); }}] : [],
      onOk: function(){
        var kv = parseFloat(k.value); if (!(kv >= 1.5)) kv = SPEED.k;
        var body = {kind: 'speed', market: mk, set: key, win: +win.value, k: kv, note: note.value.trim(), active: true};
        send(a ? {update: Object.assign({id: a.id}, body)} : {add: body}).catch(failed);
      }});
      okText(dlg, a ? 'Save' : 'Create');
    }

    // ------------------------------------------------------------ the list: alerts, what fired, Telegram
    function name(key){                                          // "BTC", "BTC Binance perp": as the server names it in the list
      var a = st.alerts.filter(function(x){ return x.market === key && x.name; })[0];
      if (a) return a.name;
      if (key.indexOf('all:') === 0) return key.slice(4);
      var info = app.marketInfo();
      if (info && info.key === key) return (info.ticker + ' ' + (info.venue || '') + ' ' + info.kind).replace(/\s+/g, ' ');
      return key;
    }
    function describe(a){
      if (a.kind === 'speed') return 'Speed ≥ ' + (+a.k) + '× normal · ' + a.win + ' min';
      var c = CONDS.filter(function(x){ return x[0] === a.cond; })[0];
      return (c ? c[1] : a.cond) + ' line · ' + setName(a.set) + (a.repeat === 'bar' ? ' · once per bar' : '');
    }
    function nowText(a){
      var n = a.now || {};
      if (!a.active) return a.fired ? 'fired ' + app.fmtT(a.fired) : 'off';
      if (n.state && n.state !== 'watching') return n.state;
      if (a.kind === 'speed') return n.ratio !== undefined && n.ratio !== null ? n.ratio.toFixed(1) + '×' : 'loading';
      return n.level !== undefined && n.level !== null ? app.fmtP(n.level) : 'loading';
    }
    function alertsTab(body){
      body.classList.add('al');
      var top = el('div', 'row al-top');
      var sp = el('button', 'btn', '+ Speed'); sp.title = 'An alert when ' + (name(app.market())) + ' trades unusually fast';
      sp.onclick = function(){ openSpeed(null); };
      top.appendChild(sp);
      var bg = el('label', 'inl'), cb = el('input'); cb.type = 'checkbox'; cb.checked = !!st.background;
      cb.onchange = function(){ send({background: cb.checked}).catch(failed); };
      bg.appendChild(cb); bg.appendChild(document.createTextNode('Watch when the app is closed'));
      bg.title = 'With this on, the chart server keeps running after you close the window, to watch the alerts that are on and send them to Telegram (nothing else runs). It stops once no alert is on.';
      top.appendChild(el('span', 'grow')); top.appendChild(bg);
      body.appendChild(top);
      var list = el('div', 'al-list'); body.appendChild(list);
      var mk = app.market(), items = st.alerts.slice().sort(function(x, y){ return (y.market === mk) - (x.market === mk) || (y.active - x.active) || (y.created - x.created); });
      if (!items.length) { list.appendChild(el('div', 'none', 'No alerts')); return; }
      items.forEach(function(a){
        var r = el('div', 'al-row' + (a.active ? '' : ' off')), on = el('input');
        on.type = 'checkbox'; on.checked = !!a.active; on.title = a.active ? 'On' : 'Off';
        on.onchange = function(){ send({update: {id: a.id, active: on.checked}}).catch(failed); };
        r.appendChild(on);
        var what = el('span', 'what', '<b>' + esc(name(a.market)) + '</b> ' + esc(describe(a)) + (a.note ? ' <span class="mut">· ' + esc(a.note) + '</span>' : ''));
        what.title = (a.count ? 'Fired ' + a.count + (a.count === 1 ? ' time' : ' times') + (a.fired ? ', last ' + app.fmtT(a.fired) : '') : 'Not fired yet') + '\nSet ' + app.fmtT(a.created);
        r.appendChild(what);
        r.appendChild(el('span', 'now' + (a.now && a.now.state && a.now.state !== 'watching' ? ' bad' : ''), esc(nowText(a))));
        var ed = el('button', 'ib', PEN); ed.title = 'Edit';
        ed.onclick = function(){ edit(a); };
        var rm = el('button', 'ib rm', X); rm.title = 'Delete';
        rm.onclick = function(){ send({delete: a.id}).catch(failed); };
        r.appendChild(ed); r.appendChild(rm);
        list.appendChild(r);
      });
    }
    function edit(a){
      if (a.kind === 'speed') return openSpeed(a);
      var d = a.market === app.market() && app.draw.find ? app.draw.find(a.drawing) : null;
      if (d) return openLine(d, a);
      // a line on another chart (or deleted): its settings only
      var cond = pick(CONDS, a.cond), rep = pick(REPEATS, a.repeat), note = text(a.note, 'Message (optional)');
      var dlg = UI.dialog({title: 'Edit alert', tabs: [{name: '', render: function(body){
        body.classList.add('msg');
        row(body, 'Market', [el('b', null, esc(name(a.market)))]);
        row(body, 'Condition', [cond]); row(body, 'Trigger', [rep]); row(body, 'Message', [note]);
      }}], extra: [{html: 'Delete', onClick: function(){ dlg.close(false); send({delete: a.id}).catch(failed); }}],
      onOk: function(){ send({update: {id: a.id, cond: cond.value, repeat: rep.value, note: note.value.trim()}}).catch(failed); }});
      okText(dlg, 'Save');
    }
    function logTab(body){
      body.classList.add('al');
      var items = st.log.slice().reverse();
      if (!items.length) { body.appendChild(el('div', 'none', 'Nothing fired yet')); return; }
      var top = el('div', 'row al-top'), clr = el('button', 'btn link', 'Clear'); clr.onclick = function(){ send({clear_log: true}).catch(failed); };
      top.appendChild(el('span', 'grow')); top.appendChild(clr); body.appendChild(top);
      items.forEach(function(e){
        var lines = String(e.text || '').split('\n'), r = el('div', 'al-log');
        var mark = e.sent === true ? '<span class="ok" title="Sent to Telegram">✓</span>' : e.sent === false ? '<span class="bad" title="' + esc(e.error || 'not sent') + '">✗</span>' : '<span class="mut" title="' + esc(e.error ? 'retrying: ' + e.error : 'sending') + '">…</span>';
        r.innerHTML = '<span class="when">' + esc(app.fmtT(e.at)) + '</span><span class="what"><b>' + esc(lines[0]) + '</b>' +
          (lines.length > 1 ? '<span class="mut">' + lines.slice(1).map(esc).join(' · ') + '</span>' : '') + '</span>' + mark;
        body.appendChild(r);
      });
    }
    function telegramTab(body){
      body.classList.add('msg', 'al');
      var t = st.telegram || {};
      if (t.connected) {
        row(body, 'Bot', [el('b', null, '@' + esc(t.bot || '')), el('span', 'mut', '→ ' + esc(t.who || ''))]);
        var test = el('button', 'btn', 'Send a test'), out = el('span', 'mut');
        test.onclick = function(){ out.textContent = '…'; app.post('/alerts', {telegram: {test: true}}).then(function(){ out.textContent = 'sent'; }, function(e){ out.textContent = e.message; }); };
        var forget = el('button', 'btn link', 'Disconnect');
        forget.onclick = function(){ send({telegram: {forget: true}}).catch(failed); };
        row(body, '', [test, out]); row(body, '', [forget]);
        return;
      }
      if (t.pending) {
        var link = el('a', 'btn', 'Open @' + esc(t.bot || '') + ' ↗'); link.href = 'https://t.me/' + encodeURIComponent(t.bot || ''); link.target = '_blank'; link.rel = 'noopener';
        var status = el('span', 'mut', 'waiting for Start…');
        row(body, 'Step 2', [link, status], 'Open the bot in Telegram and press Start (or send it any message). This window finds the chat by itself.');
        var again = el('button', 'btn link', 'Use another bot'); again.onclick = function(){ send({telegram: {forget: true}}).catch(failed); };
        row(body, '', [again]);
        find(status);
        return;
      }
      var tok = el('input', 'txt'); tok.type = 'password'; tok.placeholder = 'Bot token'; tok.autocomplete = 'off'; tok.spellcheck = false; tok.style.width = '19rem';
      var go = el('button', 'btn pri', 'Connect'), msg = el('span', 'mut');
      go.onclick = function(){
        msg.textContent = '…'; go.disabled = true;
        app.post('/alerts', {telegram: {token: tok.value.trim()}}).then(function(){ tok.value = ''; tok.blur(); return load(); }, function(e){ msg.textContent = e.message; go.disabled = false; });
      };
      tok.onkeydown = function(e){ if (e.key === 'Enter') { e.preventDefault(); go.click(); } };
      row(body, 'Step 1', [tok, go], 'In Telegram, open @BotFather, send /newbot and follow its two questions. It answers with a token (123456789:AAE…): paste it here. The token stays on this computer.');
      row(body, '', [msg]);
      setTimeout(function(){ tok.focus(); }, 0);
    }
    function find(status){                                       // step 2: ask the server every few seconds whether Start was pressed
      if (!panel || panel.finding) return;
      panel.finding = true;
      var t0 = Date.now(), p = panel;
      (function ask(){
        if (panel !== p || p.tab !== 2) { p.finding = false; return; }
        app.post('/alerts', {telegram: {find: true}}).then(function(j){
          if (j.found) { p.finding = false; load(); return; }
          if (Date.now() - t0 > 180000) { p.finding = false; status.textContent = 'no message yet: press Start in the bot, then reopen this tab'; return; }
          setTimeout(ask, 3000);
        }, function(e){ p.finding = false; status.textContent = e.message; });
      })();
    }
    var TABS = [['Alerts', alertsTab], ['Log', logTab], ['Telegram', telegramTab]];
    function openPanel(tab){
      if (panel) { panel.show(tab || 0); return; }
      var dlg = UI.dialog({title: 'Alerts', tabs: TABS.map(function(x, i){ return {name: x[0], render: function(body){ if (panel) panel.tab = i; x[1](body); }}; }),
        onOk: close, onCancel: close});
      function close(){ clearInterval(timer); panel = null; }
      dlg.el.classList.add('alerts');
      dlg.el.querySelector('.cancel').style.display = 'none'; okText(dlg, 'Close');
      var tabs = dlg.el.querySelectorAll('.tabs button');
      panel = {tab: 0, finding: false,
        show: function(i){ tabs[i].click(); },
        paint: function(){                                        // the list moved: draw the tab again (not while typing in it)
          var ae = document.activeElement;
          if (ae && dlg.el.contains(ae) && /INPUT|SELECT|TEXTAREA/.test(ae.tagName) && ae.type !== 'checkbox') return;
          if (!document.body.contains(dlg.el)) return;
          tabs[panel.tab].click();
        }};
      if (tab) panel.show(tab);
      clearInterval(timer); timer = setInterval(function(){ if (panel && panel.tab === 0) { st.rev = null; load(); } }, 5000);
      load();
    }

    $('bAlert').onclick = function(){ openPanel(0); };
    document.addEventListener('keydown', function(e){                // Alt+A: an alert on the selected line, else the list
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.code !== 'KeyA' || UI.busy(e)) return;
      e.preventDefault();
      var d = app.draw.selected && app.draw.selected();
      if (d && d.type === 'trendline') openLine(d); else openPanel(0);
    });
    load();

    return {
      onMeta: function(m){ if (m && m.alerts !== undefined && m.alerts !== st.rev) load(); },
      openLine: openLine, openSpeed: openSpeed, openPanel: openPanel,
      bell: function(d){                                         // the line's bell: 'on' (an alert is on), 'off' (only fired or off ones), or none
        var l = mine(d); if (!l.length) return null;
        return l.some(function(a){ return a.active; }) ? 'on' : 'off';
      },
      _state: function(){ return st; }
    };
  };
})();
