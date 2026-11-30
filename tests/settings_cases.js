/* Cases for static/settings.js, the chart's settings dialog. tests/test_settings.py runs them in a headless browser on a
   page with the chart library, the page's styles, ui.js and settings.js, and a stand-in for the rest of the app (a chart
   of made-up bars, settings kept in memory). The results go to #out as {cases: [{name, ok, msg}]}. */
(function(){
  'use strict';
  var results = [], cases = [];
  function test(name, fn){ cases.push({name: name, fn: fn}); }
  function assert(c, m){ if (!c) throw new Error(m || 'failed'); }
  function eq(a, b, m){ assert(JSON.stringify(a) === JSON.stringify(b), (m || '') + ': ' + JSON.stringify(a) + ' is not ' + JSON.stringify(b)); }
  function $(q){ return document.querySelector(q); }
  function $$(q){ return Array.prototype.slice.call(document.querySelectorAll(q)); }
  function css(el, prop){ return getComputedStyle(el)[prop]; }
  function rgb(s){ var c = UI.parse(s); return 'rgb(' + c.r + ', ' + c.g + ', ' + c.b + ')'; }
  function lum(s){                                                // relative luminance, for contrast ratios
    var m = s.match(/[\d.]+/g).slice(0, 3).map(function(v){ v = v / 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * m[0] + 0.7152 * m[1] + 0.0722 * m[2];
  }
  function contrast(a, b){ var x = lum(a), y = lum(b); return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); }

  // ---------------------------------------------------------------- the stand-in app
  var bars = [];
  for (var i = 0, p = 100; i < 200; i++) { var c = p * (1 + Math.sin(i) * 0.01); bars.push({t: 1.7e9 + i * 3600, o: p, h: Math.max(p, c) * 1.002, l: Math.min(p, c) * 0.998, c: c}); p = c; }
  var chart = LightweightCharts.createChart(document.getElementById('chart'), {width: 900, height: 500});
  var series = chart.addSeries(LightweightCharts.CandlestickSeries, {});
  series.setData(bars.map(function(r){ return {time: r.t, open: r.o, high: r.h, low: r.l, close: r.c}; }));
  var store = {d: {}, get: function(k){ return this.d[k]; }, set: function(k, v){ if (v === undefined) delete this.d[k]; else this.d[k] = JSON.parse(JSON.stringify(v)); }};
  var app = {store: store, chart: chart, series: series, lastBar: function(){ return bars[bars.length - 1]; }};
  function make(saved){ store.d = saved ? {appearance: JSON.parse(JSON.stringify(saved))} : {}; return DBCSettings(app); }
  function opts(){ return chart.options(); }
  function dialog(){ return $('.modal .dlg'); }
  function tab(name){ $$('.dlg .tabs button').filter(function(b){ return b.textContent === name; })[0].click(); }
  function row(name){ return $$('.dlg .row').filter(function(r){ return r.querySelector('.name').textContent === name; })[0]; }
  function preset(name){
    $$('.dlg .foot button').filter(function(b){ return /Presets/.test(b.textContent); })[0].click();
    $$('.menu button').filter(function(b){ return b.textContent.indexOf(name) === 0; })[0].click();
  }
  var legend = $('#legend'), lgBar = $('#lgBar');

  test('the defaults are the dark chart as it was: grid, scale text, borders, the page\'s UI size', function(){
    var S = make(null), o = opts(), auto = Math.round(parseFloat(getComputedStyle(document.documentElement).fontSize) * 12 / 14);
    eq(S.look(), S.PRESETS.dark, 'look');
    eq([o.grid.vertLines.color, o.grid.horzLines.color, o.grid.vertLines.visible, o.grid.vertLines.style], ['rgba(22,24,29,1)', 'rgba(22,24,29,1)', true, 0], 'grid');
    eq([o.layout.textColor, o.layout.fontSize, o.rightPriceScale.borderColor, o.timeScale.borderColor], ['rgba(168,173,184,1)', auto, 'rgba(35,38,45,1)', 'rgba(35,38,45,1)'], 'scales');
    eq([css(legend, 'color'), css(legend, 'textShadow').indexOf('rgb(11, 12, 14)') >= 0], ['rgb(168, 173, 184)', true], 'legend: the scales\' text, a halo in the background color');
  });

  test('a light chart saved before the grid and the scales could be set gets light ones (its candles stay as they were)', function(){
    var saved = {body: {show: true, up: 'rgba(46,189,133,1)', down: 'rgba(242,54,69,1)'}, wick: {show: true, up: 'rgba(0,0,0,1)', down: 'rgba(0,0,0,1)'},
                 border: {show: true, up: 'rgba(0,0,0,1)', down: 'rgba(0,0,0,1)'}, bg: {type: 'solid', color: 'rgba(255,255,255,1)', top: 'rgba(19,23,34,1)', bottom: 'rgba(11,12,14,1)'}};
    var S = make(saved), L = S.PRESETS.light, o = opts();
    eq([S.look().gridV, S.look().gridH, S.look().scales], [L.gridV, L.gridH, L.scales], 'grid and scales');
    eq([S.look().wick, S.look().border, S.look().bg.color], [saved.wick, saved.border, saved.bg.color], 'the rest as saved');
    eq([o.grid.vertLines.color, o.layout.textColor], [L.gridV.color, L.scales.text], 'on the chart');
    var halo = css(legend, 'textShadow');
    assert(halo.indexOf('rgb(255, 255, 255)') >= 0 && halo.indexOf('rgb(11, 12, 14)') < 0, 'a white halo on a white chart, not a dark one: ' + halo);
    assert(contrast(css(legend, 'color'), 'rgb(255,255,255)') >= 7, 'the legend reads on white: ' + css(legend, 'color'));
    var dark = make({bg: {type: 'solid', color: 'rgba(11,12,14,1)', top: 'rgba(0,0,0,1)', bottom: 'rgba(0,0,0,1)'}});
    eq(dark.look().scales, dark.PRESETS.dark.scales, 'a dark chart keeps dark-chart scales');
  });

  test('saved values that do not fit are left out', function(){
    var S = make({gridV: {show: 'yes', color: 'nope', style: 7}, gridH: {show: false, color: 'rgba(1,2,3,0.5)', style: 1},
                  scales: {text: 'rgba(9,9,9,1)', lines: 5, size: 99, font: 'comic'}, bg: {type: 'plaid'}});
    eq(S.look().gridV, S.PRESETS.dark.gridV, 'vertical');
    eq(S.look().gridH, {show: false, color: 'rgba(1,2,3,0.5)', style: 1}, 'horizontal');
    eq(S.look().scales, {text: 'rgba(9,9,9,1)', lines: S.PRESETS.dark.scales.lines, size: 0, font: 'system'}, 'scales');
    eq(S.look().bg.type, 'solid', 'background');
    eq([opts().grid.horzLines.visible, opts().grid.horzLines.style], [false, 1], 'on the chart');
  });

  test('the Light preset previews, Ok keeps it, and it is saved', function(){
    var S = make(null), L = S.PRESETS.light;
    S.open(); tab('Canvas');
    preset('Light');
    eq(opts().layout.background, {type: 'solid', color: L.bg.color}, 'previewed: background');
    eq([opts().grid.vertLines.color, opts().layout.textColor, series.options().upColor], [L.gridV.color, L.scales.text, L.body.up], 'previewed');
    eq(store.get('appearance'), undefined, 'nothing saved yet');
    assert(row('Vert grid lines').querySelector('.swatch i').style.background === rgb(L.gridV.color), 'the open tab shows the preset');
    tab('Symbol');
    assert(row('Body').querySelectorAll('.swatch i')[0].style.background === rgb(L.body.up), 'so does the other tab');
    dialog().querySelector('.ok').click();
    eq(store.get('appearance'), L, 'saved');
    eq(S.look(), L, 'kept');
    eq([css(lgBar.parentNode, 'color'), css(legend, 'textShadow').indexOf('rgb(255, 255, 255)') >= 0], [rgb(L.scales.text), true], 'legend');
    lgBar.className = 'up'; lgBar.innerHTML = '<span>1</span>';
    eq(css(lgBar.firstChild, 'color'), rgb(L.body.up), 'the legend\'s prices in the candles\' color');
    lgBar.className = ''; lgBar.innerHTML = '';
  });

  test('Cancel puts the chart back', function(){
    var S = make(null);
    S.open(); preset('Light');
    eq(opts().layout.textColor, S.PRESETS.light.scales.text, 'previewed');
    dialog().querySelector('.cancel').click();
    eq([opts().layout.textColor, opts().grid.vertLines.color, css(legend, 'color')], [S.PRESETS.dark.scales.text, S.PRESETS.dark.gridV.color, rgb(S.PRESETS.dark.scales.text)], 'back');
    eq(store.get('appearance'), undefined, 'nothing saved');
  });

  test('grid lines: each set on or off, its color and its style', function(){
    var S = make(null);
    S.open(); tab('Canvas');
    var v = row('Vert grid lines'), h = row('Horz grid lines');
    var cb = v.querySelector('input[type=checkbox]');
    cb.checked = false; cb.onchange();
    assert(v.querySelector('.swatch').disabled && v.querySelector('select').disabled, 'off: its color and style rest');
    var st = h.querySelector('select'); st.value = '2'; st.onchange();
    eq([opts().grid.vertLines.visible, opts().grid.horzLines.style, opts().grid.horzLines.visible], [false, 2, true], 'previewed');
    dialog().querySelector('.ok').click();
    eq([store.get('appearance').gridV.show, store.get('appearance').gridH.style], [false, 2], 'saved');
  });

  test('the scales\' text: size and font, on the chart and the legend', function(){
    var S = make(null);
    S.open(); tab('Canvas');
    var sel = row('Text').querySelectorAll('select'), size = sel[0], font = sel[1];
    assert(/^Auto \(\d+\)$/.test(size.options[0].textContent), 'auto says its size: ' + size.options[0].textContent);
    size.value = '18'; size.onchange(); font.value = 'mono'; font.onchange();
    eq([opts().layout.fontSize, opts().layout.fontFamily.indexOf('Consolas') === 0], [18, true], 'chart');
    assert(css(legend, 'fontFamily').indexOf('Consolas') >= 0, 'legend font: ' + css(legend, 'fontFamily'));
    dialog().querySelector('.ok').click();
    eq([store.get('appearance').scales.size, store.get('appearance').scales.font], [18, 'mono'], 'saved');
    make(store.get('appearance'));
    eq(opts().layout.fontSize, 18, 'loaded again');
  });

  test('the Dark preset puts the defaults back', function(){
    var S = make(JSON.parse(JSON.stringify(DBCSettings(app).PRESETS.light)));
    S.open(); preset('Dark');
    dialog().querySelector('.ok').click();
    eq(store.get('appearance'), S.PRESETS.dark, 'saved');
  });

  function newest(up){ var b = bars[bars.length - 1]; b.o = up ? 100 : 101; b.c = up ? 101 : 100; }
  function lineOf(){ var o = series.options(); return [o.priceLineVisible, o.priceLineColor, o.priceLineStyle, o.priceLineWidth]; }

  test('the price line shows on any background: a white body on a white chart takes the border\'s color', function(){
    var S = make({body: {show: true, up: 'rgba(255,255,255,1)', down: 'rgba(46,46,46,1)'}, border: {show: true, up: 'rgba(0,0,0,1)', down: 'rgba(0,0,0,1)'},
                  wick: {show: true, up: 'rgba(0,0,0,1)', down: 'rgba(0,0,0,1)'}, bg: {type: 'solid', color: 'rgba(255,255,255,1)', top: 'rgba(19,23,34,1)', bottom: 'rgba(11,12,14,1)'}});
    eq(S.look().pline, S.PRESETS.dark.pline, 'saved before the price line could be set: the default');
    newest(true); S.priceLine();
    eq(lineOf(), [true, 'rgb(0,0,0)', 2, 1], 'up: the white body would not show, its black border does');
    newest(false); S.priceLine();
    eq(lineOf()[1], 'rgb(46,46,46)', 'down: its dark body shows');
    lgBar.className = 'up'; lgBar.innerHTML = '<span>1</span>';
    eq(css(lgBar.firstChild, 'color'), 'rgb(0, 0, 0)', 'the legend\'s prices of a rising bar: the border\'s color too, not white on white');
    lgBar.className = 'dn';
    eq(css(lgBar.firstChild, 'color'), 'rgb(46, 46, 46)', 'of a falling bar: the body\'s');
    lgBar.className = ''; lgBar.innerHTML = '';
    var D = make(null);
    newest(true); D.priceLine();
    eq(lineOf()[1], 'rgb(46,189,133)', 'the dark chart: the body\'s color, as before');
    var H = make({body: {show: false, up: 'rgba(46,189,133,1)', down: 'rgba(242,54,69,1)'}, border: {show: false, up: 'rgba(0,0,0,1)', down: 'rgba(0,0,0,1)'},
                  wick: {show: true, up: 'rgba(11,12,14,0.5)', down: 'rgba(11,12,14,1)'}});
    newest(true); H.priceLine();
    eq(lineOf()[1], 'rgb(168,173,184)', 'body and border hidden, the wick the background\'s color: the scales\' text');
    var T = make({body: {show: true, up: 'rgba(46,189,133,0.1)', down: 'rgba(242,54,69,1)'}, border: {show: true, up: 'rgba(255,152,0,1)', down: 'rgba(0,0,0,1)'}});
    newest(true); T.priceLine();
    eq(lineOf()[1], 'rgb(255,152,0)', 'an almost see-through body: the border');
  });

  test('the price line: off, a fixed color, its style and width', function(){
    var S = make(null);
    newest(true); S.open();
    var r = row('Price line'), cb = r.querySelector('input[type=checkbox]'), sel = r.querySelectorAll('select'), sw = r.querySelector('.swatch');
    var mode = sel[0], style = sel[1], width = sel[2];
    assert(sw.style.display === 'none', 'the candles\' color: no swatch');
    mode.value = 'fixed'; mode.onchange();
    assert(sw.style.display === '', 'a fixed color: its swatch');
    eq(lineOf()[1], S.PRESETS.dark.pline.color, 'previewed: the fixed color');
    style.value = '0'; style.onchange(); width.value = '3'; width.onchange();
    eq(lineOf(), [true, S.PRESETS.dark.pline.color, 0, 3], 'previewed: style and width');
    cb.checked = false; cb.onchange();
    assert(mode.disabled && style.disabled && width.disabled && sw.disabled, 'off: the rest rests');
    eq(lineOf()[0], false, 'previewed: no line');
    dialog().querySelector('.ok').click();
    eq(store.get('appearance').pline, {show: false, auto: false, color: S.PRESETS.dark.pline.color, style: 0, width: 3}, 'saved');
    var again = make(store.get('appearance'));
    eq(lineOf(), [false, S.PRESETS.dark.pline.color, 0, 3], 'loaded again');
    again.open(); preset('Dark'); dialog().querySelector('.ok').click();
    eq(lineOf(), [true, 'rgb(46,189,133)', 2, 1], 'the preset puts the default back');
    var bad = make({pline: {show: 1, auto: 'no', color: 'zz', style: 7, width: 9}});
    eq(bad.look().pline, S.PRESETS.dark.pline, 'saved values that do not fit are left out');
  });

  test('both presets: the scales\' text reads on the background, the grid stays quiet', function(){
    var P = DBCSettings(app).PRESETS;
    ['dark', 'light'].forEach(function(k){
      var p = P[k], bg = rgb(p.bg.color);
      assert(contrast(rgb(p.scales.text), bg) >= 7, k + ': text ' + contrast(rgb(p.scales.text), bg).toFixed(1) + ':1');
      var g = contrast(rgb(p.gridV.color), bg);
      assert(g > 1.05 && g < 1.5, k + ': grid ' + g.toFixed(2) + ':1');
    });
  });

  // ---------------------------------------------------------------- run them, one after another
  (function next(i){
    if (i >= cases.length) { document.getElementById('out').textContent = JSON.stringify({cases: results}); return; }
    var c = cases[i];
    function done(e){
      UI.closePopup();
      var d = dialog(); if (d) d.querySelector('.cancel').click();   // (a failed case may leave its dialog open)
      results.push(e ? {name: c.name, ok: false, msg: String(e && e.stack || e)} : {name: c.name, ok: true});
      next(i + 1);
    }
    try { Promise.resolve(c.fn()).then(function(){ done(); }, done); } catch (e) { done(e); }
  })(0);
})();
