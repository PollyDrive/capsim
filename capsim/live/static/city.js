// Карта города. Кто где находится, решает сервер (town.py), здесь только рисунок и ходьба.
// Сцену с материалами и светом рисует stage.js, подписи и дождь ложатся сверху плоским слоем.
function makeCity(canvas, {color, open, hint}) {
  const MAP = [
    ['factory', 'office', 'hospital', 'home0'],
    ['home1', 'school', 'hall', 'theatre'],
    ['library', 'square', 'mall', 'home2'],
    ['temple', 'cafe', 'shop', 'home3'],
    ['stadium', 'park', 'home4', 'showroom']];
  // Вокруг города кольцо частных домов, дальше лес
  const COLS = 4, ROWS = 5, ROAD = .36, STEP = 1 + ROAD, SUBURB = 1, FOREST = 4;
  const WIDE = COLS * STEP + ROAD, LONG = ROWS * STEP + ROAD;
  const OPEN = new Set(['park', 'square', 'stadium']);
  const TONE = {Positive: '#58d6a2', Funny: '#e8dc5a', Negative: '#ff7f8c', Angry: '#ff7038'};
  const FONT = '"Avenir Next","Segoe UI",system-ui,sans-serif';
  const calm = matchMedia('(prefers-reduced-motion:reduce)');

  const stage = makeStage(canvas, {step: STEP, road: ROAD, size: LONG, middle: [WIDE / 2, LONG / 2]});
  const over = document.createElement('canvas'), ctx = over.getContext('2d');
  over.className = 'over'; over.setAttribute('aria-hidden', 'true'); canvas.after(over);

  const hash = text => { let n = 2166136261; for (const c of String(text)) n = Math.imul(n ^ c.charCodeAt(0), 16777619); n = Math.imul(n ^ n >>> 16, 2246822507); n = Math.imul(n ^ n >>> 13, 3266489909); return ((n ^ n >>> 16) >>> 0) / 4294967296; };
  const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
  const blocks = MAP.flatMap((row, j) => row.map((id, i) => ({id, i, j, n: j * COLS + i, x: ROAD + i * STEP, y: ROAD + j * STEP})));
  const blockOf = Object.fromEntries(blocks.map(b => [b.id, b]));
  const road = i => i * STEP + ROAD / 2;

  let coins = [];
  let people = new Map(), selected = null, hovered = null, bubble = null, marks = [], lines = [];
  let W = 0, H = 0, now = 0, last = 0, time = {hour: 8, paused: false, speed: 1}, codes = new Set(), asleep = new Set();

  // --- город: [вид материала] 0 штукатурка, 1 окна, 2 стекло, 3 витрина, 4 кровля, 5 зелень, 6 вода, 7 свет, 8 земля, 10 глянец ---
  const heights = {};
  function build() {
    const S = stage.still;
    // Углом (x, y) и размерами, как на плане
    const box = (x, y, w, d, z, h, c, kind = 0, seed = 0, lit = 25) => S.add('box', x + w / 2, z, y + d / 2, w, h, d, c, kind, seed, lit);
    const gable = (x, y, w, d, z, h, c) => S.add('roof', x + w / 2, z, y + d / 2, w, h, d, c, 4);
    const tube = (x, y, z, r, h, c, kind = 0) => S.add('tube', x, z, y, r * 2, h, r * 2, c, kind);
    const ball = (x, y, z, r, c, kind = 0, tall = 1) => S.add('ball', x, z, y, r * 2, r * 2 * tall, r * 2, c, kind);
    const LEAF = ['#3f5a33', '#4c6638', '#38512f', '#5a6b3a'];
    function tree(x, y, s = 1) {
      const k = hash(`${x}${y}`);
      tube(x, y, 0, .009 * s, .13 * s, '#4a3d31');
      for (let i = 0; i < 6; i++) {
        const r = hash(k + i) * .05 * s, a = i * 2.4 + k * 6;
        ball(x + Math.cos(a) * r, y + Math.sin(a) * r, (.08 + hash(i + k) * .1) * s, (.042 + hash(k * i + 1) * .026) * s, LEAF[Math.floor(hash(k + 'c' + i) * 4)], 5, .9);
      }
    }
    // Плоская крыша живёт своей жизнью: парапет, вентиляция, будка лифта
    function rooftop(x, y, w, d, z, seed, c = '#8a8780') {
      const t = .014, hgt = .028;
      box(x, y, w, t, z, hgt, c); box(x, y + d - t, w, t, z, hgt, c); box(x, y, t, d, z, hgt, c); box(x + w - t, y, t, d, z, hgt, c);
      const n = 2 + Math.floor(hash(seed + 'n') * 3);
      for (let i = 0; i < n; i++) { const a = hash(seed + 'a' + i), b = hash(seed + 'b' + i); box(x + .05 + a * (w - .2), y + .05 + b * (d - .17), .05 + b * .05, .05 + a * .03, z, .03 + a * .03, '#9a9d9e'); }
      box(x + w * .55, y + d * .2, .11, .1, z, .085, c);
    }
    const slab = (x, y, w, d, z, h, c, kind, seed, lit) => { box(x, y, w, d, z, h, c, kind, seed, lit); rooftop(x, y, w, d, z + h, seed); };
    const grass = (x, y, w, d, c = '#4d6136') => box(x, y, w, d, 0, .01, c, 5);
    const WALLS = ['#a39786', '#8b6353', '#b3aa9b', '#7b7f83', '#9c8a74', '#75564a'];

    const home = b => {
      const s = hash(b.id), wall = WALLS[Math.floor(s * 6)], {x, y, n} = b, v = (b.i + b.j * 2) % 3;
      if (v === 2) { slab(x + .08, y + .08, .3, .62, 0, .92 + Math.round(s * 3) * .115, wall, 1, s * 9, n); slab(x + .38, y + .08, .32, .34, 0, .575, WALLS[Math.floor(s * 97) % 6], 1, s * 5, n); heights[b.id] = 1.2; }
      else if (v === 1) { slab(x + .08, y + .1, .64, .3, 0, .69, wall, 1, s * 9, n); slab(x + .08, y + .4, .28, .3, 0, .46, wall, 1, s * 4, n); heights[b.id] = .7; }
      else { box(x + .08, y + .14, .64, .46, 0, .46, wall, 1, s * 9, n); gable(x + .06, y + .11, .68, .52, .46, .17, ['#5d4038', '#474b50', '#614a3b'][Math.floor(s * 31) % 3]); box(x + .2, y + .25, .05, .05, .5, .15, '#6b4d43'); box(x + .5, y + .25, .05, .05, .5, .15, '#6b4d43'); heights[b.id] = .6; }
      grass(x + .8, y + .06, .14, .64); tree(x + .87, y + .16, 1.05); tree(x + .88, y + .42, .85); tree(x + .86, y + .64, 1);
    };
    const DRAW = {
      factory({x, y, n}) {
        heights.factory = .6;
        for (const [a, h] of [[.16, 1.35], [.36, 1.18]]) { tube(x + a, y + .15, 0, .05, h, '#7a5245'); tube(x + a, y + .15, h * .86, .052, .05, '#b9b2a6'); tube(x + a, y + .15, h, .055, .02, '#4c3a34'); }
        box(x + .06, y + .26, .7, .42, 0, .36, '#7d5a4b', 1, 3, n);
        for (let i = 0; i < 4; i++) gable(x + .06, y + .26 + i * .105, .7, .105, .36, .075, '#5b6166');
        box(x + .56, y + .06, .2, .2, 0, .24, '#6c6a66', 0); tube(x + .86, y + .2, 0, .075, .3, '#8e9294', 10); tube(x + .86, y + .4, 0, .075, .24, '#8e9294', 10);
      },
      office({x, y, n}) {
        heights.office = 1.3;
        box(x + .05, y + .05, .72, .7, 0, .12, '#9b978e', 3, 8, n);
        slab(x + .1, y + .1, .34, .56, .12, 1.1, '#51646d', 2, 1, n); slab(x + .47, y + .1, .26, .42, .12, .72, '#5e6a6c', 2, 2, n);
        tube(x + .27, y + .3, 1.22, .006, .26, '#b9bcbd'); ball(x + .27, y + .3, 1.47, .012, '#ff5a45', 7);
        tree(x + .86, y + .2); tree(x + .87, y + .55, .9);
      },
      hospital({x, y, n}) {
        heights.hospital = .85;
        slab(x + .06, y + .08, .3, .62, 0, .805, '#c9cbc8', 1, 4, n); slab(x + .36, y + .08, .38, .3, 0, .575, '#c1c5c4', 1, 5, n);
        box(x + .36, y + .38, .3, .2, 0, .115, '#aab1b3', 3, 6, n);
        box(x + .185, y + .7, .045, .012, .6, .15, '#d13c3c', 7); box(x + .132, y + .7, .15, .012, .652, .045, '#d13c3c', 7);
        tube(x + .56, y + .23, .575, .1, .035, '#6e7375'); tree(x + .86, y + .14); tree(x + .88, y + .6, .9);
      },
      school({x, y, n}) {
        heights.school = .5;
        slab(x + .06, y + .08, .7, .26, 0, .46, '#b08f5f', 1, 6, n); slab(x + .06, y + .34, .24, .34, 0, .345, '#a58658', 1, 7, n);
        box(x + .42, y + .3, .16, .1, 0, .54, '#cfc4ad', 0); tube(x + .5, y + .402, .4, .035, .002, '#efe9da');
        grass(x + .34, y + .44, .42, .26); tree(x + .86, y + .2); tree(x + .86, y + .5, .8);
      },
      hall({x, y, n}) {
        heights.hall = 1.2;
        box(x + .03, y + .07, .76, .62, 0, .035, '#aaa396'); box(x + .07, y + .11, .68, .48, .035, .5, '#beb49f', 1, 8, n);
        box(x + .05, y + .09, .72, .52, .535, .03, '#cfc6b2'); for (let i = 0; i < 7; i++) tube(x + .23 + i * .06, y + .63, .035, .011, .4, '#d2cab8');
        box(x + .2, y + .59, .42, .08, .435, .05, '#cfc6b2'); gable(x + .2, y + .57, .42, .1, .485, .08, '#b5ab97');
        box(x + .32, y + .25, .18, .18, .56, .42, '#c2b8a4'); tube(x + .41, y + .432, .8, .045, .001, '#f3ead2', 9);
        tube(x + .41, y + .34, .98, .08, .06, '#c2b8a4'); ball(x + .41, y + .34, .99, .085, '#4f7466', 4, 1.1); tube(x + .41, y + .34, 1.16, .005, .2, '#b8b8b4');
      },
      theatre({x, y, n}) {
        heights.theatre = .7;
        box(x + .06, y + .08, .68, .5, 0, .46, '#9c4d42', 0, 2, n); box(x + .2, y + .08, .4, .3, .46, .24, '#87443b'); gable(x + .04, y + .06, .72, .54, .46, .13, '#494a4c');
        box(x + .06, y + .58, .68, .1, 0, .03, '#b8ae9a'); for (let i = 0; i < 6; i++) tube(x + .1 + i * .12, y + .65, .03, .016, .36, '#cdc3ae');
        box(x + .06, y + .58, .68, .1, .39, .05, '#cdc3ae'); box(x + .1, y + .582, .6, .006, .06, .28, '#ffb868', 9); box(x + .2, y + .684, .4, .006, .4, .03, '#ffc777', 7);
      },
      library({x, y, n}) {
        heights.library = .55;
        box(x + .05, y + .06, .74, .64, 0, .05, '#a8a194'); slab(x + .09, y + .1, .66, .54, .05, .3, '#b0a58f', 3, 9, n);
        box(x + .2, y + .2, .42, .34, .35, .16, '#8fa3a8', 2, 9, n); tree(x + .87, y + .2, .9); tree(x + .87, y + .5, 1.1);
      },
      temple({x, y, n}) {
        heights.temple = 1.1;
        box(x + .12, y + .14, .52, .48, 0, .42, '#d5d0c4', 0); box(x + .1, y + .12, .56, .52, .42, .025, '#c4beb0');
        for (const [a, b] of [[.22, .24], [.54, .24], [.22, .52], [.54, .52]]) { tube(x + a, y + b, .44, .045, .11, '#d5d0c4'); ball(x + a, y + b, .53, .055, '#a98534', 10, 1.2); }
        tube(x + .38, y + .38, .44, .1, .2, '#dcd7cc'); ball(x + .38, y + .38, .6, .12, '#b8903a', 10, 1.25); tube(x + .38, y + .38, .88, .005, .17, '#d0a748', 10); box(x + .35, y + .377, .06, .006, .98, .006, '#d0a748', 10);
        for (const a of [.24, .38, .52]) box(x + a - .018, y + .62, .036, .004, .1, .2, '#ffbf73', 9);
        for (const [a, b] of [[.08, .84], [.88, .12], [.88, .55]]) tree(x + a, y + b, 1.1);
      },
      cafe({x, y, n}) {
        heights.cafe = .5;
        box(x + .08, y + .08, .6, .46, 0, .15, '#5c4a3d', 3, 11, n); slab(x + .08, y + .08, .6, .46, .15, .23, '#83604c', 1, 11, n);
        box(x + .08, y + .54, .6, .09, .135, .012, '#6d3f30');
        for (const [a, b] of [[.18, .76], [.42, .78], [.66, .76]]) { tube(x + a, y + b, 0, .004, .13, '#777a7b'); tube(x + a, y + b, .055, .03, .006, '#a08a70'); S.add('roof', x + a, .13, y + b, .14, .035, .14, '#c9bda6'); S.add('roof', x + a, .13, y + b, .14, .035, .14, '#c9bda6', 0, 0, 25, Math.PI / 2); }
      },
      shop({x, y, n}) {
        heights.shop = .4; box(x + .06, y + .08, .68, .5, 0, .16, '#54615a', 3, 12, n); slab(x + .06, y + .08, .68, .5, .16, .13, '#77827a', 0, 12, n);
        box(x + .06, y + .58, .68, .08, .15, .012, '#3f5a49'); box(x + .16, y + .582, .48, .008, .2, .055, '#7fd69b', 7);
      },
      mall({x, y, n}) {
        heights.mall = .55; slab(x + .04, y + .06, .74, .64, 0, .42, '#8f8c92', 2, 13, n); box(x + .04, y + .06, .74, .64, .15, .03, '#5f5d63');
        box(x + .24, y + .2, .34, .32, .42, .1, '#7e929a', 2, 14, n); box(x + .5, y + .7, .2, .01, .28, .1, '#ff9a5c', 7); box(x + .78, y + .2, .01, .2, .28, .1, '#7fb4ff', 7);
      },
      showroom({x, y, n}) {
        heights.showroom = .32; box(x + .06, y + .08, .68, .42, 0, .22, '#6b7579', 2, 15, n); box(x + .03, y + .05, .74, .5, .22, .035, '#c8cac8'); box(x + .3, y + .552, .24, .008, .225, .025, '#ffffff', 7);
        for (const [a, c] of [[.16, '#7c2320'], [.4, '#d4d5d3'], [.64, '#223a55']]) auto(S, x + a, y + .68, .5, c);
      },
      park({x, y}) {
        heights.park = .12; grass(x + .03, y + .03, .94, .94); box(x + .42, y + .03, .07, .94, .008, .004, '#8d8574'); box(x + .03, y + .5, .94, .06, .008, .004, '#8d8574');
        tube(x + .72, y + .74, .004, .17, .009, '#8d8574'); tube(x + .72, y + .74, .006, .155, .009, '#203a40', 6);
        for (const [a, b, s] of [[.1, .1, 1.5], [.28, .14, 1.2], [.6, .1, 1.3], [.84, .13, 1.5], [.12, .36, 1.2], [.66, .36, 1.1], [.88, .42, 1.3], [.1, .7, 1.4], [.27, .86, 1.2], [.92, .92, 1.1], [.3, .64, .9]]) tree(x + a, y + b, s);
      },
      square({x, y}) {
        heights.square = .1; box(x + .02, y + .02, .96, .96, 0, .006, '#a39a8a'); for (let i = 0; i < 5; i++) { box(x + .02 + i * .235, y + .02, .02, .96, .001, .006, '#7f776a'); box(x + .02, y + .02 + i * .235, .96, .02, .001, .006, '#7f776a'); }
        tube(x + .5, y + .5, 0, .19, .04, '#9b9384'); tube(x + .5, y + .5, .02, .17, .022, '#20393f', 6); tube(x + .5, y + .5, .02, .03, .12, '#a59c8b'); tube(x + .5, y + .5, .13, .07, .012, '#b0a795'); tube(x + .5, y + .5, .14, .012, .06, '#b0a795');
        for (const [a, b] of [[.1, .1], [.9, .1], [.1, .9], [.9, .9]]) tree(x + a, y + b, .9);
      },
      stadium({x, y}) {
        heights.stadium = .22; tube(x + .5, y + .5, 0, .41, .008, '#8a4b38'); tube(x + .5, y + .5, .002, .335, .009, '#4c6a35', 5);
        box(x + .27, y + .497, .46, .005, .006, .008, '#cfd3c6'); tube(x + .5, y + .5, .003, .06, .0095, '#cfd3c6'); tube(x + .5, y + .5, .004, .055, .0095, '#4c6a35', 5);
        // Трибуны стоят с дальней стороны, чтобы не закрывать поле
        for (let i = 0; i < 15; i++) { const a = Math.PI * (.76 + i * .07); for (let r = 0; r < 4; r++) S.add('box', x + .5 + Math.cos(a) * (.425 + r * .022), 0, y + .5 + Math.sin(a) * (.425 + r * .022), .024, .04 + r * .035, .115, r % 2 ? '#8f959a' : '#6e7a88', 0, 0, 25, -a); }
        for (const [a, b] of [[.06, .06], [.94, .06], [.06, .94], [.94, .94]]) { tube(x + a, y + b, 0, .007, .5, '#8c9092'); box(x + a - .035, y + b - .008, .07, .016, .47, .045, '#f4f7ff', 7); }
      },
    };
    S.clear();
    S.add('box', WIDE / 2, -.02, LONG / 2, 90, .02, 90, '#808080', 8);
    for (const b of blocks) (DRAW[b.id] ?? home)(b);
    for (const b of blocks) for (const p of [.34, 1.02]) for (const [a, c] of [[.03, p - ROAD / 2], [p - ROAD / 2, .03]]) {
      if (a > .97 || c > .97) continue;
      tube(b.x + a, b.y + c, 0, .004, .24, '#54585a'); box(b.x + a - (a < c ? .04 : .006), b.y + c - (a < c ? .006 : .04), a < c ? .045 : .012, a < c ? .012 : .045, .24, .007, '#ffd9a0', 7);
    }
    // За окраиной лес: он закрывает и дороги, город на них кончается
    const far = 40, west = -FOREST * STEP, east = (COLS + FOREST) * STEP + ROAD, north = west, south = (ROWS + FOREST) * STEP + ROAD, FIELD = '#43562f';
    grass(west - far, north - far, far, south - north + 2 * far, FIELD); grass(east - ROAD, north - far, far, south - north + 2 * far, FIELD);
    grass(west, north - far, east - west, far, FIELD); grass(west, south - ROAD, east - west, far, FIELD);
    for (let j = -FOREST; j < ROWS + FOREST; j++) for (let i = -FOREST; i < COLS + FOREST; i++) {
      const ring = Math.max(-i, -j, i - COLS + 1, j - ROWS + 1);
      if (ring <= 0) continue;
      const x = ROAD + i * STEP, y = ROAD + j * STEP, s = hash(`${i}:${j}`);
      if (ring > SUBURB) {
        const left = i < 0 ? x - ROAD : x, top = j < 0 ? y - ROAD : y;
        grass(left, top, STEP, STEP, '#43562f');
        for (let k = 0; k < 11; k++) tree(left + hash(s + 'x' + k) * STEP, top + hash(s + 'y' + k) * STEP, 1.3 + hash(s + 's' + k) * .9);
        continue;
      }
      grass(x + .03, y + .03, .94, .94);
      for (let k = 0; k < 3; k++) {
        const r = hash(s + 'h' + k), a = x + (k % 2 ? .6 : .12), b = y + (k > 1 ? .62 : .14);
        box(a, b, .26, .2, 0, .15, WALLS[Math.floor(r * 53) % 6], 1, r * 20, 25); gable(a - .015, b - .015, .29, .23, .15, .1, ['#5d4038', '#474b50', '#614a3b'][Math.floor(r * 31) % 3]);
      }
      for (const [a, b] of [[.5, .18], [.68, .7], [.1, .5], [.92, .45]]) tree(x + a, y + b, .9 + s * .5);
    }
    stage.ready();
  }
  // Машина: x, y — середина, turn — куда смотрит (0 вдоль улицы на восток)
  function auto(pile, x, y, turn, c, lights) {
    const yaw = -turn * Math.PI, a = Math.cos(turn * Math.PI), b = Math.sin(turn * Math.PI);
    pile.add('box', x, .012, y, .15, .026, .066, c, 10, 0, 25, yaw); pile.add('box', x - a * .008, .036, y - b * .008, .08, .024, .056, '#14181b', 10, 0, 25, yaw); pile.add('box', x - a * .008, .058, y - b * .008, .066, .004, .052, c, 10, 0, 25, yaw);
    for (const s of [-.046, .046]) pile.add('box', x + a * s, 0, y + b * s, .026, .024, .07, '#111213', 0, 0, 25, yaw);
    if (lights) { pile.add('box', x + a * .075, .02, y + b * .075, .004, .01, .056, '#fff0cf', 7, 0, 25, yaw); pile.add('box', x - a * .075, .022, y - b * .075, .004, .008, .056, '#ff3020', 7, 0, 25, yaw); }
  }

  // --- свет: солнце, верх неба, горизонт, экспозиция по часам ---
  const LIGHT = [
    [0, [.12, .17, .3], [.006, .01, .03], [.03, .042, .08], 1.5], [5, [.12, .16, .28], [.012, .02, .055], [.07, .07, .12], 1.45],
    [6.5, [2.2, .95, .42], [.12, .16, .33], [.85, .43, .28], .85], [8.5, [3.9, 2.75, 1.7], [.13, .26, .56], [.5, .58, .68], .66],
    [13, [4, 3.5, 2.85], [.12, .27, .62], [.44, .58, .74], .62], [17.5, [4, 2.4, 1.2], [.13, .23, .48], [.68, .55, .46], .72],
    [19.6, [2.6, .95, .34], [.13, .13, .3], [.95, .4, .24], .98], [21, [.22, .2, .34], [.025, .035, .1], [.16, .1, .16], 1.4], [24, [.12, .17, .3], [.006, .01, .03], [.03, .042, .08], 1.5]];
  const blend = (a, b, k) => a.map((v, i) => v + (b[i] - v) * k), sky = {rain: 0, storm: 0, heat: 0};
  function light(dt) {
    const h = time.hour, i = LIGHT.findIndex(l => l[0] > h), a = LIGHT[i - 1], b = LIGHT[i], k = (h - a[0]) / (b[0] - a[0]);
    for (const c in sky) { const want = codes.has(c) ? 1 : 0; sky[c] += (want - sky[c]) * (calm.matches ? 1 : Math.min(1, dt * 1.4)); }
    const night = clamp(h < 12 ? (7 - h) / 1.6 : (h - 18.6) / 1.9, 0, 1), day = clamp((h - 5.4) / 15.4, 0, 1), up = Math.sin(day * Math.PI), wet = Math.min(1, sky.rain + sky.storm);
    let sun = blend(a[1], b[1], k), zenith = blend(a[2], b[2], k), horizon = blend(a[3], b[3], k), bright = a[4] + (b[4] - a[4]) * k;
    const grey = v => { const l = v[0] * .3 + v[1] * .59 + v[2] * .11; return [l * .84, l, l * 1.22]; };
    sun = blend(sun, sun.map(v => v * .07), wet); zenith = blend(zenith, grey(zenith).map(v => v * (1.25 - sky.storm * .75)), wet); horizon = blend(horizon, grey(horizon).map(v => v * (.78 - sky.storm * .4)), wet);
    sun = blend(sun, [sun[0] * 1.18, sun[1] * .98, sun[2] * .66], sky.heat); horizon = blend(horizon, [horizon[0] * 1.35, horizon[1] * 1.08, horizon[2] * .72], sky.heat);
    const dark = Math.max(night, sky.storm * .42, sky.rain * .16), flash = sky.storm > .6 && !calm.matches && hash(Math.floor(now * 2)) > .94 ? 1.35 : 1;
    const dir = night > .6 ? [-.5, .8, -.35] : [Math.cos(day * Math.PI) * .95, .14 + up * .82, .5 - up * .1];
    return {sunDir: dir, sunColor: sun, zenith: zenith.map(v => v * flash), horizon: horizon.map(v => v * flash), night: dark, wet, haze: .13 + wet * .2 + sky.heat * .14, exposure: bright * flash * (1 - sky.storm * .22), time: now};
  }

  // --- жители ---
  function spot(p) {
    const b = blockOf[p.place], r = Math.random, open = OPEN.has(p.place);
    if (open) return [b.x + .12 + r() * .76, b.y + .12 + r() * .76];
    if (p.place.startsWith('home')) return [b.x + .4, b.y + .82];
    return p.side ? [b.x + .1 + p.k * .8, b.y + .8 + r() * .15] : [b.x + .8 + r() * .15, b.y + .1 + p.k * .8];
  }
  // Ходят только по тротуарам: у каждого квартала дорожка вдоль восточного и южного края.
  // Дорожки продолжают друг друга через улицу, и как раз там нарисована зебра.
  const EDGE = .945;  // где дорожка внутри квартала; у каждого свой сдвиг, чтобы не идти гуськом
  function route(p) {
    const own = EDGE + (p.k - .5) * .04, X = i => ROAD + i * STEP + own, Y = j => ROAD + j * STEP + own;
    const cell = (v, n) => clamp(Math.floor(v / STEP), 0, n - 1), near = (a, c) => Math.abs(a - c) < .004;
    const b = blockOf[p.place], end = spot(p), i = cell(p.x, COLS), j = cell(p.y, ROWS), path = [];
    // Сначала на дорожку: вдоль улицы (row) или поперёк (col)
    let row = near(p.y, Y(j)) ? j : null, col = near(p.x, X(i)) ? i : null, x = p.x, y = p.y;
    if (row == null && col == null) {
      if (x - ROAD - i * STEP > .78 && !OPEN.has(blocks[j * COLS + i].id)) { col = i; x = X(i); } else { row = j; y = Y(j); }
      path.push([x, y]);
    }
    const side = !OPEN.has(p.place) && !p.place.startsWith('home') && !p.side;  // вход с восточной стороны
    const best = (n, line, from, to) => [...Array(n).keys()].reduce((m, c) => Math.abs(from - line(c)) + Math.abs(to - line(c)) < Math.abs(from - line(m)) + Math.abs(to - line(m)) - 1e-6 ? c : m, 0);
    if (side) {
      if (col !== b.i) {
        if (row == null) { row = best(ROWS, Y, y, end[1]); path.push([x, Y(row)]); }
        path.push([X(b.i), Y(row)]);
      }
      path.push([X(b.i), end[1]], end);
    } else {
      if (row !== b.j) {
        if (col == null) { col = best(COLS, X, x, end[0]); path.push([X(col), Y(row)]); }
        path.push([X(col), Y(b.j)]);
      }
      path.push([end[0], Y(b.j)], end);
    }
    return path;
  }
  function go(p, place, jump) {
    p.place = place;
    if (jump || calm.matches) { [p.x, p.y] = spot(p); p.path = []; } else p.path = route(p);
    p.rest = 2 + Math.random() * 8;
  }
  const inside = p => !p.path.length && p.place.startsWith('home');
  const pace = () => ({.25: .45, 1: .8, 5: 2, 30: 6})[time.speed] ?? 1;
  function walk(p, dt) {
    let left = dt * pace() * (.8 + p.k * .4);
    while (left > 0 && p.path.length) {
      const [tx, ty] = p.path[0], dx = tx - p.x, dy = ty - p.y, d = Math.hypot(dx, dy);
      if (d > .001) p.turn = Math.atan2(dx, dy);
      if (d <= left) { p.x = tx; p.y = ty; left -= d; p.path.shift(); } else { p.x += dx / d * left; p.y += dy / d * left; left = 0; p.step += dt * 11; }
    }
    if (p.path.length || inside(p) || calm.matches) return;
    // Постояв, человек переходит на другое место рядом
    if ((p.rest -= dt) < 0) { p.path = [spot(p)]; p.rest = 4 + Math.random() * 9; }
  }
  // Рост по меркам города: этаж .115, машина .062 в высоту. Чуть крупнее настоящего, чтобы людей было видно
  const SIZE = .56, TALL = .15 * SIZE;
  function figure(p) {
    const {x, y, turn} = p, moving = p.path.length > 0, swing = moving ? Math.sin(p.step) * .02 : 0, fx = Math.sin(turn), fy = Math.cos(turn), side = .013;
    // Размеры и сдвиги от точки, где стоит человек, даны для роста .15
    const M = (form, dx, z, dy, w, h, d, ...rest) => stage.moving.add(form, x + dx * SIZE, z * SIZE, y + dy * SIZE, w * SIZE, h * SIZE, d * SIZE, ...rest);
    for (const s of [-1, 1]) M('box', fy * side * s + fx * swing * s, 0, -fx * side * s + fy * swing * s, .02, .07, .022, '#23262b', 0, 0, 25, turn);
    M('box', 0, .066, 0, .054, .055, .032, p.color, 0, 0, 25, turn);
    for (const s of [-1, 1]) M('box', fy * .033 * s - fx * swing * s * .7, .064, -fx * .033 * s - fy * swing * s * .7, .013, .052, .016, p.color, 0, 0, 25, turn);
    M('ball', 0, .121, 0, .029, .034, .029, p.skin); M('ball', -fx * .003, .13, -fy * .003, .032, .027, .032, p.hair);
    if (sky.rain + sky.storm > .5) { M('tube', 0, .1, 0, .003, .08, .003, '#333'); M('ball', 0, .16, 0, .11, .035, .11, p.umbrella, 0); }
    if (p.id === selected || p.id === hovered) { stage.moving.add('tube', x, .003, y, .11, .003, .11, '#ffffff', 7); stage.moving.add('tube', x, .004, y, .09, .004, .09, '#2a2d30'); }
  }

  // --- машины: просто жизнь улиц, в симуляции их нет ---
  const PAINT = ['#d9d9d6', '#1d2124', '#5c6468', '#6d2220', '#233b56', '#a9adaf', '#c7a34c'];
  const cars = Array.from({length: 9}, (_, i) => ({k: hash('car' + i), along: i % 2, line: Math.floor(hash('line' + i) * ((i % 2 ? ROWS : COLS) + 1)), way: i % 4 < 2 ? 1 : -1, c: PAINT[i % 7], pos: hash('pos' + i) * 20}));
  function traffic(dt) {
    const from = -SUBURB * STEP, busy = time.hour > 7 && time.hour < 21 ? 9 : time.hour > 5 && time.hour < 23.5 ? 5 : 2;
    cars.slice(0, busy).forEach(c => {
      const span = ((c.along ? COLS : ROWS) + 2 * SUBURB) * STEP;
      const line = road(c.line) + c.way * (c.along ? .062 : -.062), front = pos => c.way > 0 ? from + pos : from + span - pos;
      // Пропускает пешехода на зебре и не наезжает на машину впереди
      const ahead = v => { const gap = (v - front(c.pos)) * c.way; return gap > .02 && gap < .17; };
      const wait = [...people.values()].some(p => p.path.length && Math.abs((c.along ? p.y : p.x) - road(c.line)) < ROAD / 2 && ahead(c.along ? p.x : p.y))
        || cars.slice(0, busy).some(o => o !== c && o.along === c.along && o.line === c.line && o.way === c.way && (o.pos - c.pos + span) % span < .2 && (o.pos - c.pos + span) % span > 0);
      if (!calm.matches && !wait) c.pos = (c.pos + dt * (.55 + c.k * .3) * Math.min(3, pace() + .3)) % span;
      const run = front(c.pos);
      auto(stage.moving, c.along ? run : line, c.along ? line : run, (c.along ? 0 : .5) + (c.way > 0 ? 0 : 1), c.c, true);
    });
  }

  // --- плоский слой ---
  const at = (x, y, z) => { const [u, v] = stage.project(x, z, y); return [u * W, v * H]; };
  const headOf = p => { if (!inside(p)) return at(p.x, p.y, TALL + .03); const b = blockOf[p.place]; return at(b.x + .4, b.y + .4, heights[p.place] + .05); };
  const source = id => people.has(id) ? headOf(people.get(id)) : at(blockOf.hall.x + .41, blockOf.hall.y + .34, 1.38);

  let boxes = [];
  function label(text, x, y, tone, strong) {
    ctx.font = `${strong ? 600 : 500} 14px ${FONT}`;
    const w = ctx.measureText(text).width + (tone ? 34 : 22), h = 30, left = clamp(x - 18, 8, Math.max(8, W - w - 8));
    let top = Math.max(top0, y - h - 26);
    for (const b of boxes) if (left < b[0] + b[2] && left + w > b[0] && Math.abs(top - b[1]) < h + 4) top = b[1] + h + 6;
    boxes.push([left, top, w]);
    ctx.strokeStyle = '#ffffffb0'; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(clamp(x, left + 8, left + w - 8), top + h); ctx.stroke();
    ctx.fillStyle = '#14181ce6'; ctx.beginPath(); ctx.roundRect(left, top, w, h, 6); ctx.fill();
    if (tone) { ctx.fillStyle = tone; ctx.beginPath(); ctx.arc(left + 14, top + h / 2, 4, 0, 7); ctx.fill(); }
    ctx.fillStyle = '#f3f4f2'; ctx.textBaseline = 'middle'; ctx.fillText(text, left + (tone ? 24 : 11), top + h / 2 + 1);
  }
  let top0 = 8;
  function drawLines(dt) {
    lines = lines.filter(l => (l.age += dt) < 1.7 && people.has(l.to));
    for (const l of lines) {
      const [x0, y0] = source(l.from), [x1, y1] = headOf(people.get(l.to)), k = 1 - Math.pow(1 - Math.min(1, l.age / .7), 3);
      const cx = (x0 + x1) / 2, cy = Math.min(y0, y1) - 26 - Math.abs(x1 - x0) * .2, mx = x0 + (cx - x0) * k, my = y0 + (cy - y0) * k, ex = mx + (cx + (x1 - cx) * k - mx) * k, ey = my + (cy + (y1 - cy) * k - my) * k;
      const fade = clamp((1.7 - l.age) * 1.3, 0, 1), g = ctx.createLinearGradient(x0, y0, ex, ey || y0 + 1);
      g.addColorStop(0, TONE[l.tone] + '10'); g.addColorStop(1, TONE[l.tone]);
      ctx.globalAlpha = fade * .9; ctx.strokeStyle = g; ctx.lineWidth = 1.3; ctx.beginPath(); ctx.moveTo(x0, y0); ctx.quadraticCurveTo(mx, my, ex, ey); ctx.stroke();
      ctx.fillStyle = TONE[l.tone]; ctx.beginPath(); ctx.arc(ex, ey, 2.4, 0, 7); ctx.fill();
    }
    ctx.globalAlpha = 1;
  }
  function drawMarks(dt) {
    marks = marks.filter(m => (m.age += dt) < 3 && (m.id == null || people.has(m.id)));
    for (const m of marks) {
      const [x, y] = source(m.id), k = Math.min(1, m.age / .9);
      ctx.strokeStyle = ctx.fillStyle = TONE[m.tone]; ctx.lineWidth = 1.5;
      if (!calm.matches && k < 1) { ctx.globalAlpha = 1 - k; ctx.beginPath(); ctx.arc(x, y - 4, 4 + k * 18, 0, 7); ctx.stroke(); }
      ctx.globalAlpha = clamp(3 - m.age, 0, 1); ctx.beginPath(); ctx.arc(x, y - 4, 3.6, 0, 7); ctx.fill();
    }
    ctx.globalAlpha = 1;
  }
  // Цена всплывает над покупателем
  function drawCoins(dt) {
    coins = coins.filter(c => (c.age += dt) < 2.4 && people.has(c.id));
    ctx.font = `600 14px ${FONT}`; ctx.textBaseline = 'middle'; ctx.lineWidth = 3; ctx.lineJoin = 'round';
    for (const c of coins) {
      const [x, y] = source(c.id), top = y - 16 - (calm.matches ? 0 : c.age * 14);
      ctx.globalAlpha = clamp((2.4 - c.age) * 1.5, 0, 1); ctx.strokeStyle = '#14181cd0'; ctx.strokeText(c.text, x + 6, top); ctx.fillStyle = '#ffd27a'; ctx.fillText(c.text, x + 6, top);
    }
    ctx.globalAlpha = 1;
  }
  function drawSmoke(night) {
    const b = blockOf.factory;
    if (!b.busy) return;
    const unitPx = at(b.x, b.y, 1)[1] - at(b.x, b.y, 2)[1], tint = Math.round(200 - night * 140);
    for (const [a, h, o] of [[.16, 1.37, 0], [.36, 1.2, .4]]) for (let i = 0; i < 9; i++) {
      const k = calm.matches ? i / 9 : (now * .11 + i / 9 + o) % 1, [x, y] = at(b.x + a + k * .5, b.y + .15 - k * .25, h + k * .75), r = unitPx * (.04 + k * .19), g = ctx.createRadialGradient(x, y, 0, x, y, r);
      g.addColorStop(0, `rgba(${tint},${tint},${tint + 4},${.32 * (1 - k)})`); g.addColorStop(1, `rgba(${tint},${tint},${tint + 4},0)`);
      ctx.fillStyle = g; ctx.fillRect(x - r, y - r, r * 2, r * 2);
    }
  }
  function drawRain() {
    const force = Math.max(sky.rain * .6, sky.storm), n = Math.round(force * W * H / 2600);
    if (n < 5) return;
    const slant = sky.storm * .3 + .06;
    for (const layer of [0, 1, 2]) {
      const len = 12 + layer * 11, speed = 1.3 + layer * .7;
      ctx.strokeStyle = `rgba(215,228,240,${.2 + layer * .09})`; ctx.lineWidth = .8 + layer * .3; ctx.beginPath();
      for (let i = layer; i < n; i += 3) { const v = calm.matches ? i * .37 % 1 : (now * speed + i * .37) % 1, x = (i * .6180339 % 1) * (W + 200) - v * H * slant, y = v * (H + 60) - 30; ctx.moveTo(x, y); ctx.lineTo(x - len * slant, y + len); }
      ctx.stroke();
    }
  }

  // --- кадр ---
  let detail = Math.min(devicePixelRatio, 1.6), slow = 0;
  function fit() {
    W = canvas.clientWidth; H = canvas.clientHeight;
    const d = devicePixelRatio, w = Math.round(W * d), h = Math.round(H * d);
    if (over.width !== w || over.height !== h) { over.width = w; over.height = h; }
    stage.resize(Math.max(2, Math.round(W * detail)), Math.max(2, Math.round(H * detail)));
  }
  function frame(stamp) {
    requestAnimationFrame(frame);
    if (stamp - last < 30) return;
    // Слабой видеокарте — меньше точек, а не меньше кадров
    // Паузы длиннее 0,2 с — это браузер притормозил скрытую вкладку
    if (last && stamp - last < 200) { slow = stamp - last > 55 ? slow + 1 : Math.max(0, slow - .5); if (slow > 25 && detail > .7) { detail *= .8; slow = 0; } }
    const real = Math.min(.1, (stamp - last) / 1000), dt = time.paused ? 0 : real;
    last = stamp;
    people.forEach(p => walk(p, dt));
    const area = canvas.getBoundingClientRect();
    if (area.bottom < 0 || !area.width || !area.height) return;
    now += dt; fit(); glide();

    // Окна горят там, где кто-то не спит
    const count = {}, up = {}, awake = people.size ? 1 - asleep.size / people.size : 1, lit = new Float32Array(26);
    people.forEach(p => { if (p.path.length < 2) { count[p.place] = (count[p.place] ?? 0) + 1; if (!asleep.has(p.id)) up[p.place] = (up[p.place] ?? 0) + 1; } });
    for (const b of blocks) { b.busy = count[b.id] ?? 0; lit[b.n] = b.id.startsWith('home') ? (up[b.id] ? .2 + .55 * up[b.id] / b.busy : .03) : b.busy ? .8 : .1; }
    lit[25] = .06 + .44 * awake;

    stage.moving.clear(); traffic(dt); people.forEach(p => { if (!inside(p)) figure(p); });
    const lamp = light(real); stage.draw({...lamp, lit});

    ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0); ctx.clearRect(0, 0, W, H); boxes = [];
    drawSmoke(lamp.night); drawRain(); drawLines(dt); drawMarks(dt); drawCoins(dt);
    const chosen = people.get(hovered) ?? people.get(selected);
    if (chosen && bubble?.id !== chosen.id) label(chosen.name, ...headOf(chosen), null, true);
    if (bubble && (bubble.age += dt) < 4.5) { if (bubble.id == null || people.has(bubble.id)) label(bubble.text, ...source(bubble.id), TONE[bubble.tone]); } else bubble = null;
  }

  // --- мышь и касание ---
  function find(e) {
    const r = canvas.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
    let best = null, near = e.pointerType === 'touch' ? 22 : 13;
    people.forEach(p => { if (inside(p)) return; const [x, y] = at(p.x, p.y, TALL / 2), d = Math.hypot(x - mx, y - my); if (d < near) { near = d; best = p; } });
    if (best) return {person: best.id, walking: best.path.length > 1};
    const [o, d] = stage.ray(mx / W, my / H);
    let hit = null, first = Infinity;
    for (const b of blocks) {
      const side = OPEN.has(b.id) ? 1 : .8, low = [b.x, 0, b.y], high = [b.x + side, heights[b.id], b.y + side];
      for (const [lo, hi] of [[low, high], [low, [b.x + 1, .01, b.y + 1]]]) {
        let a = 0, z = Infinity;
        for (let i = 0; i < 3; i++) { const t = [(lo[i] - o[i]) / d[i], (hi[i] - o[i]) / d[i]].sort((p, q) => p - q); a = Math.max(a, t[0]); z = Math.min(z, t[1]); }
        if (a <= z && a < first) { first = a; hit = b; }
      }
    }
    return hit && {place: hit.id, count: [...people.values()].filter(p => p.place === hit.id).length};
  }
  const view = {turn: .7854, tilt: .6, zoom: 1.12}, HOME = {...view};
  function glide() { const c = stage.camera; for (const k in view) c[k] += (view[k] - c[k]) * (calm.matches ? 1 : .22); }
  const zoom = by => { view.zoom = clamp(view.zoom * by, .8, 2.6); };
  const fingers = new Map();
  let dragged = 0;
  const point = e => { const hit = find(e); hovered = hit?.person ?? null; canvas.classList.toggle('hit', !!hovered); hint(hit); return hit; };
  const spread = () => { const [a, b] = [...fingers.values()]; return Math.hypot(a[0] - b[0], a[1] - b[1]); };
  const release = e => { fingers.delete(e.pointerId); canvas.classList.remove('grab'); };

  if (stage) {
    build();
    canvas.addEventListener('pointerdown', e => { if (!fingers.size) dragged = 0; fingers.set(e.pointerId, [e.clientX, e.clientY]); });
    canvas.addEventListener('pointermove', e => {
      const was = fingers.get(e.pointerId);
      if (!was) return void point(e);
      const dx = e.clientX - was[0], dy = e.clientY - was[1], before = fingers.size === 2 && spread();
      fingers.set(e.pointerId, [e.clientX, e.clientY]); dragged += Math.hypot(dx, dy);
      if (before) return void zoom(spread() / before);
      if (dragged < 5) return;
      if (!canvas.hasPointerCapture(e.pointerId)) canvas.setPointerCapture(e.pointerId);
      canvas.classList.add('grab'); view.turn -= dx * .006; view.tilt = clamp(view.tilt + dy * .004, .3, 1.3);
    });
    canvas.addEventListener('pointerup', release); canvas.addEventListener('pointercancel', release);
    canvas.addEventListener('pointerleave', () => { hovered = null; hint(null); });
    canvas.addEventListener('wheel', e => { e.preventDefault(); zoom(Math.exp(-e.deltaY * .0015)); }, {passive: false});
    canvas.addEventListener('click', e => { if (dragged > 5) return; const hit = point(e); if (hit?.person) open(hit.person); });
    canvas.addEventListener('webglcontextlost', () => location.reload());
    requestAnimationFrame(frame);
  }
  hint(null);

  // Внешность одна и та же в городе и на аватарке
  const SKIN = ['#d9b394', '#c0906b', '#8d5f43', '#5c3d2c'], HAIR = ['#1c1714', '#3a2a20', '#6b4a30', '#8d8780', '#241c19'], CLOTH = ['#1c1f24', '#2d3b4d', '#5b2a2a', '#3c4a3c'];
  const pick = (list, id, salt) => list[Math.floor(hash(id + salt) * list.length)];
  const look = id => ({skin: pick(SKIN, id, 's'), hair: pick(HAIR, id, 'h'), umbrella: pick(CLOTH, id, 'u'), cut: Math.floor(hash(id + 'cut') * 3)});

  return {
    works: !!stage, look,
    load(agents, where) {
      const old = people;
      people = new Map(agents.map(a => {
        const k = hash(a.id);
        const p = old.get(a.id) ?? {id: a.id, name: a.name, color: color(a), ...look(a.id), k, side: hash(a.id + 'd') < .6, step: 0, turn: k * 6, path: []};
        if (p.place !== where[a.id]) go(p, where[a.id], true);
        return [a.id, p];
      }));
      marks = []; lines = []; coins = []; bubble = null;
    },
    sleep(ids) { asleep = ids; },
    move(to) { for (const [id, place] of Object.entries(to)) if (people.has(id)) go(people.get(id), place); },
    say(post) {
      marks.push({id: post.author_id, tone: post.sentiment, age: 0});
      if (marks.length > 24) marks.shift();
      // Текст держится хотя бы секунду, новость города важнее обычного поста
      if (bubble && post.author_id && bubble.age < (bubble.id == null ? 4 : 1.2)) return;
      const room = clamp(Math.floor(W / 14), 18, 64);
      bubble = {id: post.author_id, tone: post.sentiment, age: 0, text: post.text.length > room ? post.text.slice(0, room).replace(/[\s.,:;!?]+$/, '') + '…' : post.text};
    },
    buy(id, price) { coins.push({id, text: `−${price.toFixed(1).replace('.', ',')}`, age: 0}); if (coins.length > 24) coins.shift(); },
    care(id, text) { coins.push({id, text, age: 0}); if (coins.length > 24) coins.shift(); },
    touch(post, ids) { for (const to of ids) if (lines.length < 60) lines.push({from: post.author_id, to, tone: post.sentiment, age: 0}); },
    clock(c) { time = {hour: (c.t / 60 + 8) % 24, paused: c.paused || c.status !== 'running', speed: c.speed}; codes = new Set((c.conditions ?? []).map(x => x.code)); },
    select(id) { selected = id; },
    // Сколько места сверху занято панелью: подписи туда не заходят
    margin(px) { top0 = px + 8; },
    zoom, turn(by) { view.turn += by; }, reset() { const laps = Math.round((view.turn - HOME.turn) / 6.28319) * 6.28319; stage.camera.turn -= laps; Object.assign(view, HOME); },
  };
}
