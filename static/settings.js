/* Chart settings, like TradingView's: Symbol tab (candle body / borders / wick, each on/off with up and down colors; the
   price line: on/off, the newest candle's color or a fixed one, style and width) and Canvas tab (background, solid or
   gradient; the vertical and horizontal grid lines; the scales' text: color, size and font, and their border lines).
   Every color has an opacity. Presets set all of it at once (Dark is the default, Light for a white chart). Changes
   preview live; Ok keeps them (saved in data/settings.json through the server), Cancel puts the chart back. The legend
   at the top left follows the chart: its text is the scales' text color and font, its halo the background color.
   Exposes window.DBCSettings(app). */
(function(){
  'use strict';
  var UP = 'rgba(46,189,133,1)', DN = 'rgba(242,54,69,1)', BG = 'rgba(11,12,14,1)';
  // fonts for the scales (and the legend): the key is what is saved
  var FONTS = {
    system:    ['System', '-apple-system,"Segoe UI",Inter,Roboto,sans-serif'],
    trebuchet: ['Trebuchet MS', '"Trebuchet MS",Roboto,Ubuntu,sans-serif'],
    arial:     ['Arial', 'Arial,Helvetica,sans-serif'],
    verdana:   ['Verdana', 'Verdana,Geneva,sans-serif'],
    tahoma:    ['Tahoma', 'Tahoma,Geneva,sans-serif'],
    mono:      ['Consolas', 'Consolas,"Cascadia Mono","Courier New",monospace']
  };
  var STYLES = [[0, 'Solid'], [2, 'Dashed'], [1, 'Dotted']];     // the chart library's LineStyle numbers
  var SIZES = [11, 12, 13, 14, 15, 16, 17, 18, 20];                // px; 0 = follow the page's UI size
  var WIDTHS = [1, 2, 3, 4];                                       // the price line's, px
  var SHOWS = 1.5;                                                 // a color shows on the background from this contrast ratio on
  // the price line: auto = the newest candle's color (as it shows on the background), else `color`; style and width as above
  var PLINE = {show:true, auto:true, color:'rgba(41,98,255,1)', style:2, width:1};
  var PRESETS = {
    dark: {
      body:   {show:true,  up:UP, down:DN},
      border: {show:false, up:UP, down:DN},
      wick:   {show:true,  up:UP, down:DN},
      bg:     {type:'solid', color:BG, top:'rgba(19,23,34,1)', bottom:BG},
      gridV:  {show:true, color:'rgba(22,24,29,1)', style:0},
      gridH:  {show:true, color:'rgba(22,24,29,1)', style:0},
      scales: {text:'rgba(168,173,184,1)', lines:'rgba(35,38,45,1)', size:0, font:'system'},
      pline:  PLINE
    },
    light: {
      body:   {show:true,  up:'rgba(8,153,129,1)', down:'rgba(242,54,69,1)'},
      border: {show:false, up:'rgba(8,153,129,1)', down:'rgba(242,54,69,1)'},
      wick:   {show:true,  up:'rgba(8,153,129,1)', down:'rgba(242,54,69,1)'},
      bg:     {type:'solid', color:'rgba(255,255,255,1)', top:'rgba(255,255,255,1)', bottom:'rgba(240,243,250,1)'},
      gridV:  {show:true, color:'rgba(233,236,242,1)', style:0},
      gridH:  {show:true, color:'rgba(233,236,242,1)', style:0},
      scales: {text:'rgba(19,23,34,1)', lines:'rgba(214,218,226,1)', size:0, font:'system'},
      pline:  PLINE
    }
  };
  var DEFAULTS = PRESETS.dark;
  var NONE = 'rgba(0,0,0,0)';
  function copy(o){ return JSON.parse(JSON.stringify(o)); }
  function bright(s){ var c = UI.parse(s); return !!c && (c.r*299 + c.g*587 + c.b*114) / 1000 > 150; }
  function topColor(bg){ return bg.type === 'gradient' ? bg.top : bg.color; }
  function ok(f, v){                                              // a saved value this field can take
    if (f === 'type') return v === 'solid' || v === 'gradient';
    if (f === 'font') return FONTS.hasOwnProperty(v);
    if (f === 'style') return STYLES.some(function(s){ return s[0] === v; });
    if (f === 'size') return v === 0 || (v >= 8 && v <= 32);
    if (f === 'width') return WIDTHS.indexOf(v) >= 0;
    return typeof v !== 'string' || !!UI.parse(v);               // (a color)
  }
  function merge(def, got){                                     // saved values over defaults, ignoring anything malformed
    var out = copy(def);
    if (!got || typeof got !== 'object') return out;
    if (!got.scales && got.bg && typeof got.bg === 'object' && bright(topColor(got.bg))) {   // a light chart saved before the grid and the
      ['gridV', 'gridH', 'scales'].forEach(function(k){ out[k] = copy(PRESETS.light[k]); });   // scales could be set: theirs match it
    }
    Object.keys(out).forEach(function(k){
      var g = got[k]; if (!g || typeof g !== 'object') return;
      Object.keys(out[k]).forEach(function(f){
        if (typeof g[f] === typeof out[k][f] && ok(f, g[f])) out[k][f] = g[f];
      });
    });
    return out;
  }
  function solid(s){ var c = UI.parse(s); return c ? 'rgb(' + c.r + ',' + c.g + ',' + c.b + ')' : s; }
  function lum(c){                                                // relative luminance (WCAG)
    var f = function(v){ v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
  }
  function over(c, bg){ return {r: c.r * c.a + bg.r * (1 - c.a), g: c.g * c.a + bg.g * (1 - c.a), b: c.b * c.a + bg.b * (1 - c.a), a: 1}; }
  function contrast(a, b){ var x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); }
  function backdrop(bg){                                          // the background a line sits on (a gradient's middle)
    var t = UI.parse(bg.type === 'gradient' ? bg.top : bg.color) || {r:0,g:0,b:0,a:1}, b = UI.parse(bg.bottom) || t;
    return bg.type === 'gradient' ? {r: (t.r + b.r) / 2, g: (t.g + b.g) / 2, b: (t.b + b.b) / 2, a: 1} : t;
  }
  // The newest candle's color for the price line: its body's, or, when that would not show on the background (a white body
  // on a white chart, a hidden or see-through body), its border's, its wick's, else the scales' text color. Solid.
  function inkOf(l, up){
    var k = up ? 'up' : 'down', bg = backdrop(l.bg);
    var tries = [l.body.show && l.body[k], l.border.show && l.border[k], l.wick.show && l.wick[k]];
    for (var i = 0; i < tries.length; i++) {
      var c = tries[i] && UI.parse(tries[i]);
      if (c && contrast(over(c, bg), bg) >= SHOWS) return solid(tries[i]);
    }
    return solid(l.scales.text);
  }

  window.DBCSettings = function(app){
    var look = merge(DEFAULTS, app.store.get('appearance')), shown = look, lineNow = null;
    function autoPx(){ return Math.round((parseFloat(getComputedStyle(document.documentElement).fontSize) || 14) * 12 / 14); }   // as the page's UI size

    // The price line and its label on the price axis (one color for both): the newest candle's color as it shows on the
    // background (inkOf), or the fixed one. Called again whenever the newest bar changes.
    function priceLine(){
      var p = shown.pline, b = app.lastBar();
      var o = {priceLineVisible: p.show, priceLineColor: !p.auto ? p.color : b ? inkOf(shown, b.c >= b.o) : '', priceLineStyle: p.style, priceLineWidth: p.width};
      var key = JSON.stringify(o);
      if (key !== lineNow) { lineNow = key; app.series.applyOptions(o); }
    }
    function apply(l){
      shown = l;
      var font = FONTS[l.scales.font][1];
      document.getElementById('chart').style.background = l.bg.type === 'gradient'   // the chart is whole even pixels: its box
        ? 'linear-gradient(' + l.bg.top + ',' + l.bg.bottom + ')' : l.bg.color;        // shows round its edges in the same color
      app.chart.applyOptions({
        layout: {background: l.bg.type === 'gradient' ? {type:'gradient', topColor:l.bg.top, bottomColor:l.bg.bottom} : {type:'solid', color:l.bg.color},
                 textColor: l.scales.text, fontSize: l.scales.size || autoPx(), fontFamily: font},
        grid: {vertLines: {visible: l.gridV.show, color: l.gridV.color, style: l.gridV.style},
               horzLines: {visible: l.gridH.show, color: l.gridH.color, style: l.gridH.style}},
        rightPriceScale: {borderColor: l.scales.lines},
        timeScale: {borderColor: l.scales.lines}
      });
      app.series.applyOptions({
        upColor: l.body.show ? l.body.up : NONE, downColor: l.body.show ? l.body.down : NONE,
        borderVisible: l.border.show, borderUpColor: l.border.up, borderDownColor: l.border.down,
        wickVisible: l.wick.show, wickUpColor: l.wick.up, wickDownColor: l.wick.down
      });
      // what sits on the chart (the legend, the A / L buttons) takes its colors from here: see #wrap in app.css
      var w = document.getElementById('wrap') || document.documentElement;
      w.style.setProperty('--cbg', solid(topColor(l.bg)));
      w.style.setProperty('--ctx', solid(l.scales.text));
      w.style.setProperty('--cfont', font);
      w.style.setProperty('--cup', inkOf(l, true));              // the legend's prices: in the candles' colors, as they show
      w.style.setProperty('--cdn', inkOf(l, false));             // on the background (a white body on a white chart: its border's)
      priceLine();
    }
    apply(look);

    var colors = {get: function(){ return app.store.get('customColors') || []; }, set: function(list){ app.store.set('customColors', list); }};

    function select(list, value, onChange){                     // list: [[value, text], ...]; numbers stay numbers
      var s = UI.el('select', null, list.map(function(o){ return '<option value="' + UI.esc(String(o[0])) + '">' + UI.esc(o[1]) + '</option>'; }).join(''));
      s.value = String(value);
      s.onchange = function(){ onChange(typeof list[0][0] === 'number' ? +s.value : s.value); };
      s.set = function(v){ s.value = String(v); };
      return s;
    }

    function open(){
      var draft = copy(look), swatches = [];
      function preview(){ apply(draft); }
      function candleRow(body, name, part){
        var row = UI.el('div', 'row');
        var nm = UI.el('label', 'name'), cb = UI.el('input'); cb.type = 'checkbox'; cb.checked = draft[part].show;
        nm.appendChild(cb); nm.appendChild(document.createTextNode(name));
        var ctl = UI.el('div', 'ctl');
        var up = UI.swatch(draft[part].up, function(v){ draft[part].up = v; preview(); }, colors);
        var dn = UI.swatch(draft[part].down, function(v){ draft[part].down = v; preview(); }, colors);
        up.title = name + ' of rising bars'; dn.title = name + ' of falling bars';
        function enable(){ up.disabled = dn.disabled = !cb.checked; }
        cb.onchange = function(){ draft[part].show = cb.checked; enable(); preview(); };
        enable();
        ctl.appendChild(up); ctl.appendChild(dn);
        row.appendChild(nm); row.appendChild(ctl); body.appendChild(row);
        swatches.push(function(){ cb.checked = draft[part].show; up.set(draft[part].up); dn.set(draft[part].down); enable(); });
      }
      function gridRow(body, name, part, title){                 // a set of grid lines: on or off, its color, its style
        var row = UI.el('div', 'row');
        var nm = UI.el('label', 'name'), cb = UI.el('input'); cb.type = 'checkbox'; cb.checked = draft[part].show;
        nm.appendChild(cb); nm.appendChild(document.createTextNode(name)); nm.title = title;
        var ctl = UI.el('div', 'ctl');
        var sw = UI.swatch(draft[part].color, function(v){ draft[part].color = v; preview(); }, colors);
        var st = select(STYLES, draft[part].style, function(v){ draft[part].style = v; preview(); });
        sw.title = title + ': color'; st.title = title + ': style';
        function enable(){ sw.disabled = st.disabled = !cb.checked; }
        cb.onchange = function(){ draft[part].show = cb.checked; enable(); preview(); };
        enable();
        ctl.appendChild(sw); ctl.appendChild(st);
        row.appendChild(nm); row.appendChild(ctl); body.appendChild(row);
        swatches.push(function(){ cb.checked = draft[part].show; sw.set(draft[part].color); st.set(draft[part].style); enable(); });
      }
      function priceRow(body){                                   // the price line: on or off, whose color, its style and width
        var p = function(){ return draft.pline; };
        var row = UI.el('div', 'row');
        var nm = UI.el('label', 'name'), cb = UI.el('input'); cb.type = 'checkbox'; cb.checked = p().show;
        nm.appendChild(cb); nm.appendChild(document.createTextNode('Price line'));
        nm.title = 'The line at the current price, and its label on the price scale';
        var ctl = UI.el('div', 'ctl');
        var mode = select([['bar', 'Candle color'], ['fixed', 'Fixed color']], p().auto ? 'bar' : 'fixed', function(v){ p().auto = v === 'bar'; enable(); preview(); });
        var sw = UI.swatch(p().color, function(v){ p().color = v; preview(); }, colors);
        var st = select(STYLES, p().style, function(v){ p().style = v; preview(); });
        var wd = select(WIDTHS.map(function(w){ return [w, w + ' px']; }), p().width, function(v){ p().width = v; preview(); });
        mode.title = 'Candle color: the newest candle\'s (its border\'s or wick\'s where the body would not show on the background); or one fixed color';
        sw.title = 'Price line: color'; st.title = 'Price line: style'; wd.title = 'Price line: width';
        function enable(){ mode.disabled = sw.disabled = st.disabled = wd.disabled = !cb.checked; sw.style.display = p().auto ? 'none' : ''; }
        cb.onchange = function(){ p().show = cb.checked; enable(); preview(); };
        enable();
        [mode, sw, st, wd].forEach(function(x){ ctl.appendChild(x); });
        row.appendChild(nm); row.appendChild(ctl); body.appendChild(row);
        swatches.push(function(){ cb.checked = p().show; mode.set(p().auto ? 'bar' : 'fixed'); sw.set(p().color); st.set(p().style); wd.set(p().width); enable(); });
      }
      var tabs = [
        {name:'Symbol', render: function(body){
          swatches = [];
          body.appendChild(UI.el('div', 'sect', 'Candles'));
          candleRow(body, 'Body', 'body'); candleRow(body, 'Borders', 'border'); candleRow(body, 'Wick', 'wick');
          body.appendChild(UI.el('div', 'sect next', 'Lines'));
          priceRow(body);
        }},
        {name:'Canvas', render: function(body){
          swatches = [];
          body.appendChild(UI.el('div', 'sect', 'Chart basic styles'));
          var row = UI.el('div', 'row'), ctl = UI.el('div', 'ctl');
          row.appendChild(UI.el('span', 'name', 'Background'));
          var sel = UI.el('select', null, '<option value="solid">Solid</option><option value="gradient">Gradient</option>');
          sel.value = draft.bg.type;
          var one = UI.swatch(draft.bg.color, function(v){ draft.bg.color = v; preview(); }, colors);
          var top = UI.swatch(draft.bg.top, function(v){ draft.bg.top = v; preview(); }, colors);
          var bot = UI.swatch(draft.bg.bottom, function(v){ draft.bg.bottom = v; preview(); }, colors);
          top.title = 'Top'; bot.title = 'Bottom';
          function shape(){ var g = draft.bg.type === 'gradient'; one.style.display = g ? 'none' : ''; top.style.display = bot.style.display = g ? '' : 'none'; }
          sel.onchange = function(){ draft.bg.type = sel.value; shape(); preview(); };
          [sel, one, top, bot].forEach(function(x){ ctl.appendChild(x); });
          row.appendChild(ctl); body.appendChild(row); shape();
          swatches.push(function(){ sel.value = draft.bg.type; one.set(draft.bg.color); top.set(draft.bg.top); bot.set(draft.bg.bottom); shape(); });
          gridRow(body, 'Vert grid lines', 'gridV', 'Vertical grid lines (at the dates)');
          gridRow(body, 'Horz grid lines', 'gridH', 'Horizontal grid lines (at the prices)');

          body.appendChild(UI.el('div', 'sect next', 'Scales'));
          var tr = UI.el('div', 'row'), tc = UI.el('div', 'ctl');
          tr.appendChild(UI.el('span', 'name', 'Text'));
          var txt = UI.swatch(draft.scales.text, function(v){ draft.scales.text = v; preview(); }, colors);
          var size = select([[0, 'Auto (' + autoPx() + ')']].concat(SIZES.map(function(v){ return [v, String(v)]; })), draft.scales.size,
                            function(v){ draft.scales.size = v; preview(); });
          var font = select(Object.keys(FONTS).map(function(k){ return [k, FONTS[k][0]]; }), draft.scales.font,
                            function(v){ draft.scales.font = v; preview(); });
          txt.title = 'The prices and dates on the scales, and the legend at the top left: color';
          size.title = 'Font size of the prices and dates'; font.title = 'Font of the prices and dates, and of the legend';
          [txt, size, font].forEach(function(x){ tc.appendChild(x); });
          tr.appendChild(tc); body.appendChild(tr);
          var lr = UI.el('div', 'row'), lc = UI.el('div', 'ctl');
          lr.appendChild(UI.el('span', 'name', 'Lines'));
          var lines = UI.swatch(draft.scales.lines, function(v){ draft.scales.lines = v; preview(); }, colors);
          lines.title = 'The scales\' border lines';
          lc.appendChild(lines); lr.appendChild(lc); body.appendChild(lr);
          swatches.push(function(){ txt.set(draft.scales.text); size.set(draft.scales.size); font.set(draft.scales.font); lines.set(draft.scales.lines); });
        }}
      ];
      function use(name){ draft = copy(PRESETS[name]); swatches.forEach(function(f){ f(); }); preview(); }
      UI.dialog({
        title: 'Settings', tabs: tabs,
        extra: [{html: 'Presets ▾', onClick: function(){
          UI.menu(this, [{head: 'Presets'}, {html: 'Dark (default)', onClick: function(){ use('dark'); }}, {html: 'Light', onClick: function(){ use('light'); }}]);
        }}],
        onOk: function(){ look = draft; apply(look); app.store.set('appearance', look); },
        onCancel: function(){ apply(look); }
      });
    }

    return {open: open, apply: function(){ apply(look); }, look: function(){ return look; }, priceLine: priceLine,
            DEFAULTS: DEFAULTS, PRESETS: PRESETS, merge: merge};
  };
})();
