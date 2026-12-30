/* Scale transfer between two orthomosaics of one place: the check page of the Seals Scale plugin.
   Control points are shown in pairs (left: reference flight with known k, right: flight to check); the user checks and moves them.
   Scale of the pair = distance on the right image / distance on the left image; k of the right flight = k of the left flight x scale.
   Data come from data.js (window.SP_DATA), written by the plugin. "Save result" sends the result to the plugin on this computer
   (SP_DATA.save_url). Opened as a file from its folder the page sends nothing and saves the result as a file. */
(function () {
'use strict';
const D = window.SP_DATA, $ = id => document.getElementById(id);
if (!D || !D.pairs || !D.pairs.length) { document.body.innerHTML = '<p style="padding:2em;font:16px sans-serif;color:#eee">data.js: no data / нет данных</p>'; return; }
const TILE = D.tile || 512, KEY = 'scale-points:' + (D.version || '0') + ':', N = D.nodes, PAIRS = D.pairs, MINI = 170;
const SAVE_URL = D.save_url && location.protocol !== 'file:' ? D.save_url : null;      // the plugin that opened the page takes the result

/* ------------------------------------------------------------------ texts */
const TXT = {
  en: {
    title: 'Scale transfer: control points', relief: 'relief (R)', seals: 'seals', marks: 'marks (H)', free: 'separate windows (L)', save: 'Save result', load: 'Load', lang: 'RU',
    pFree: 'The windows move separately (L). Find the same rock in both windows, then Ctrl+click it in one window and Ctrl+click it in the other.', putOther: 'Now Ctrl+click the same place in the other window.', putHere: 'Ctrl+click the same place here',
    linked: 'The windows move together again. Next points: Ctrl+click, the pair is put near its place.',
    pTied: 'The points you have not touched do not agree with the points you have checked or moved (by more than {0} m). The windows are tied to your points only. Put each of the other points right with a right click, or remove it (Del).', tiedOn: 'The other points do not agree with yours: the windows are now tied to the points you have checked or moved.',
    pLone: 'Now everything hangs on point {0} alone: it was moved, but not confirmed, and stands {1} m from the place the other {2} points give it. Those points agree with each other. If the point was moved by accident, put it back.', bBack: 'Put point {0} back',
    aside: 'the mark of point {0} stands {1} m from the place your points give it: a right click puts it where you click',
    capA: 'reference flight', capB: 'flight to check', m: 'm', part: 'part', kRods: 'k by rods {0} (rods {1}, SD {2})', kRodsShort: 'k by rods {0}', kPlain: 'k {0}',
    other: 'the other image is shown', noRelief: 'no relief: the image is shown', empty: 'this place is not on this image',
    g1: 'seals', g2: 'rods (check)', g3: 'other',
    pAuto: 'First points were found automatically ({0} points in all).', pChain: 'First points are computed through a third flight. Put each of them exactly.',
    pGeo: 'No automatic points. The images are placed by drone coordinates only: find the same rocks and add points (Ctrl+click).', pChain0: 'No automatic points. The images are placed through a third flight: find the same rocks and add points (Ctrl+click).',
    pPart: 'Another part of the site ({0} points found, violet dots) lies differently on the two images: it is {1} against the part with the control points. Its own scale is {2}: {3}.', pPartTurn: 'turned by {0}°', pPartShift: 'shifted by {0} m', pPartSame: 'less than 0.1% apart', pPartRods: 'Rods of the reference flight on it: {0}.',
    pByRods: 'The control points are on the part where rods of the reference flight lay.', pLargest: 'The control points are on the largest part.', pPartK: 'k of the flight to check holds for the part with the control points; on the other part lengths may differ from it by up to {0}%.',
    pRods: 'Rods of the reference flight are shown as white lines: {0} of {1} lie within {2} m of the control points found.', pRodsFar: 'k of the reference flight was measured where its rods lay; the check takes it as the same on the rocks with the control points.',
    gapOver: 'By this placing the images overlap: {0}% of the smaller one.', gapNear: 'By this placing the images do not overlap: {0} m between them. Drone coordinates can be tens of metres off, so look at both images.', gapFar: 'By this placing the images do not overlap: {0} m between them. If there is no common ground, choose "no common ground" below.',
    hScale: 'Scale of the right image to the left', byOk: 'by checked points ({0})', byAll: 'by all points left ({0})', byAuto: 'automatic ({0} points)', need: 'check at least 3 points',
    kA: 'k of the reference flight', kB: 'k of the flight to check', kBown: 'k by its own rods', diff: 'difference', over: 'lengths on it are {0}% too long', under: 'lengths on it are {0}% too short', exact: 'lengths on it are true',
    rms: 'Misfit of checked points (RMS)', cm: 'cm', rot: 'turn', deg: '°',
    hPts: 'Control points', cN: 'No.', cSrc: 'found by', cSt: 'state', cRes: 'misfit, cm',
    sTex: 'image', sRel: 'relief', sPred: 'computed', sUser: 'by hand', stNew: 'not checked', stOk: 'checked', stDel: 'removed', moved: 'moved',
    bOk: 'Right → next (Enter)', bDel: 'Remove (Del)', bRestore: 'Restore (Del)', bNew: 'New point (N)', bUndo: 'Undo (Ctrl+Z)',
    hStatus: 'Pair:', ps: 'in work', psDone: 'done', psNone: 'no common ground', psSkip: 'skip', notePh: 'note', bReset: 'Reset the pair',
    askReset: 'Return the first points of this pair? Your changes of this pair will be lost.', allOk: 'All points of the pair are checked. Next pair: PageDown.', allOkOne: 'All points are checked. Now press "Save result".', titleOf: 'Scale transfer: {0}',
    saved: 'Result saved: {0}', sent: 'Result sent to Metashape: see its window.', notSent: 'Could not send the result: {0}. A file is saved instead.', loaded: 'Pairs loaded: {0}', badFile: 'This file does not fit.',
    autosave: 'Changes are kept in the browser by themselves. The result file is made by "Save result".',
    autosaveUrl: '"Save result" sends the result to Metashape. You can save more than once: the last one counts.',
    prog: 'pairs done: {0} of {1} · points checked: {2}', noPts: 'no points yet', outside: 'The point falls outside the other image.',
    todoBtn: 'Not finished: {0}', todoTitle: 'Not finished: {0} of {1} pairs', todoIntro: 'Click a row to open the pair. A pair is finished when it is marked "done" and all its points are checked or removed, or when it is marked "no common ground".', todoNone: 'All pairs are finished.',
    tdNotStarted: 'not started: {0} points to check', tdNoPts: 'not started: no points. Add them (Ctrl+click) or choose "no common ground"', tdWork: 'in work: {0} points checked, {1} not checked', tdAllOk: 'all points are checked ({0}), but the pair is not marked "done"',
    tdDoneNew: 'marked "done", but {0} points are not checked', tdDoneFew: 'marked "done", but only {0} points are checked: the scale needs at least 3', tdSkip: 'put off: marked "skip"',
    tdNone: 'marked "no common ground", but {0} common points were found automatically. Check the points of the pair or remove them', tdNoneOk: 'marked "no common ground", but {0} points are checked',
    helpTitle: 'How to work',
    helpIntro: 'Each control point is one place on the ground marked on both images. Look at both windows: the crosses must stand on the same place of the same rock. If they do, press <kbd>Enter</kbd>. If not, move one of the crosses. Points that cannot be checked (water, algae, a moved log) are removed with <kbd>Del</kbd>. 6–12 checked points spread over the whole place are enough. If much time passed between the flights, algae and grass look different: switch to the relief (<kbd>R</kbd>) and compare the shape of the rocks. If the first points stand on wrong places, put one of them right: from then on the windows follow the points you have checked or moved, and each next point is shown at the place where it must stand.',
    help: [['Enter', 'the point is right; go to the next one'], ['Del', 'remove the point (press again to restore)'], ['drag a cross', 'move the point'], ['right click', 'put the chosen point here'], ['arrows', 'move the point by one screen pixel (Shift: by five) in the window under the cursor'],
      ['Ctrl+click', 'new point here; its pair on the other image is computed, check it'], ['L', 'the windows move separately / together. While they move separately, a new point is put by two Ctrl+clicks: on the rock in one window, then on the same rock in the other'], ['N', 'new point in the centres of both windows'], ['Space (hold)', 'show the other image in the window under the cursor: if the point is right, the picture does not jump at the cross'],
      ['R', 'image / shaded relief'], ['H', 'hide / show marks'], ['wheel', 'zoom'], ['drag the image', 'move both windows; with Shift only one window (also on the small map). With "separate windows" it is the other way round'], ['Tab, Shift+Tab', 'next / previous point'], ['C', 'chosen point to the centre'], ['F', 'whole image'],
      ['PageDown, PageUp', 'next / previous pair'], ['U', 'list of the pairs that are not finished'], ['Ctrl+Z', 'undo'], ['Ctrl+S', 'save the result']],
    helpEnd: 'The small map in the corner shows the whole image; click it to go there. The circle in the other window shows where the cursor is.', close: 'Close'
  },
  ru: {
    title: 'Перенос масштаба: контрольные точки', relief: 'рельеф (R)', seals: 'тюлени', marks: 'метки (H)', free: 'окна раздельно (L)', save: 'Сохранить результат', load: 'Загрузить', lang: 'EN',
    pFree: 'Окна двигаются раздельно (L). Найдите в обоих окнах один и тот же камень: Ctrl+щелчок по нему в одном окне, потом Ctrl+щелчок в другом.', putOther: 'Теперь Ctrl+щелчок по тому же месту в другом окне.', putHere: 'Ctrl+щелчок по тому же месту здесь',
    linked: 'Окна снова двигаются вместе. Следующие точки: Ctrl+щелчок, пара ставится рядом со своим местом.',
    pTied: 'Нетронутые точки не сходятся с теми, что вы сверили или передвинули (больше чем на {0} м). Окна привязаны только к вашим точкам. Остальные точки ставьте на место правой кнопкой или убирайте (Del).', tiedOn: 'Остальные точки не сходятся с вашими: окна теперь привязаны к точкам, которые вы сверили или передвинули.',
    pLone: 'Сейчас всё держится на одной точке {0}: она сдвинута, но не подтверждена и стоит в {1} м от места, которое ей дают остальные точки ({2}). Остальные согласны между собой. Если точка сдвинута случайно, верните её на место.', bBack: 'Вернуть точку {0} на место',
    aside: 'метка точки {0} стоит в {1} м от места, которое дают ваши точки: правая кнопка ставит её туда, куда щёлкнете',
    capA: 'опорный полёт', capB: 'проверяемый полёт', m: 'м', part: 'часть', kRods: 'k по рейкам {0} (реек {1}, SD {2})', kRodsShort: 'k по рейкам {0}', kPlain: 'k {0}',
    other: 'показан другой снимок', noRelief: 'рельефа нет: показан снимок', empty: 'этого места на этом снимке нет',
    g1: 'тюлени', g2: 'рейки (проверка)', g3: 'прочий',
    pAuto: 'Первые точки найдены автоматически (всего {0} точек).', pChain: 'Первые точки рассчитаны через третий полёт. Поставьте каждую точно.',
    pGeo: 'Автоматических точек нет. Снимки совмещены только по координатам дрона: найдите одни и те же камни и поставьте точки (Ctrl+щелчок).', pChain0: 'Автоматических точек нет. Снимки совмещены через третий полёт: найдите одни и те же камни и поставьте точки (Ctrl+щелчок).',
    pPart: 'Ещё одна часть лежбища (найдено точек: {0}, фиолетовые точки) лежит на двух снимках по-разному: она {1} относительно части с контрольными точками. Её собственный масштаб {2}: {3}.', pPartTurn: 'повёрнута на {0}°', pPartShift: 'сдвинута на {0} м', pPartSame: 'расхождение меньше 0.1%', pPartRods: 'Реек опорного полёта на ней: {0}.',
    pByRods: 'Контрольные точки взяты на той части, где лежали рейки опорного полёта.', pLargest: 'Контрольные точки взяты на самой большой части.', pPartK: 'k проверяемого полёта верен для части с контрольными точками; на другой части длины могут отличаться от него до {0}%.',
    pRods: 'Рейки опорного полёта показаны белыми линиями: {0} из {1} лежат не дальше {2} м от найденных контрольных точек.', pRodsFar: 'k опорного полёта измерен там, где лежали рейки; при проверке он принят таким же на скалах с контрольными точками.',
    gapOver: 'При таком совмещении снимки перекрываются: {0}% меньшего снимка.', gapNear: 'При таком совмещении снимки не перекрываются: между ними {0} м. Координаты дрона могут ошибаться на десятки метров, поэтому посмотрите оба снимка.', gapFar: 'При таком совмещении снимки не перекрываются: между ними {0} м. Если общих участков нет, выберите внизу «общих участков нет».',
    hScale: 'Масштаб правого снимка к левому', byOk: 'по сверенным точкам ({0})', byAll: 'по всем оставленным ({0})', byAuto: 'автоматически ({0} точек)', need: 'сверьте не меньше 3 точек',
    kA: 'k опорного полёта', kB: 'k проверяемого полёта', kBown: 'k по своим рейкам', diff: 'расхождение', over: 'длины на нём завышены на {0}%', under: 'длины на нём занижены на {0}%', exact: 'длины на нём верны',
    rms: 'Расхождение сверенных точек (СКО)', cm: 'см', rot: 'поворот', deg: '°',
    hPts: 'Контрольные точки', cN: '№', cSrc: 'как найдена', cSt: 'состояние', cRes: 'расх., см',
    sTex: 'снимок', sRel: 'рельеф', sPred: 'расчёт', sUser: 'вручную', stNew: 'не сверена', stOk: 'сверена', stDel: 'убрана', moved: 'сдвинута',
    bOk: 'Верно → дальше (Enter)', bDel: 'Убрать (Del)', bRestore: 'Вернуть (Del)', bNew: 'Новая точка (N)', bUndo: 'Отменить (Ctrl+Z)',
    hStatus: 'Пара:', ps: 'в работе', psDone: 'готово', psNone: 'общих участков нет', psSkip: 'пропустить', notePh: 'заметка', bReset: 'Сбросить пару',
    askReset: 'Вернуть исходные точки этой пары? Ваши правки этой пары пропадут.', allOk: 'Все точки пары сверены. Следующая пара: PageDown.', allOkOne: 'Все точки сверены. Теперь нажмите «Сохранить результат».', titleOf: 'Перенос масштаба: {0}',
    saved: 'Результат сохранён: {0}', sent: 'Результат передан в Metashape: смотрите его окно.', notSent: 'Не удалось передать результат: {0}. Вместо этого сохранён файл.', loaded: 'Загружено пар: {0}', badFile: 'Файл не подходит.',
    autosave: 'Правки запоминаются в браузере сами. Файл результата делает кнопка «Сохранить результат».',
    autosaveUrl: 'Кнопка «Сохранить результат» передаёт результат в Metashape. Сохранять можно несколько раз: считается последний.',
    prog: 'готово пар: {0} из {1} · сверено точек: {2}', noPts: 'точек пока нет', outside: 'Точка попадает за край другого снимка.',
    todoBtn: 'Не закончено: {0}', todoTitle: 'Не закончено: {0} из {1} пар', todoIntro: 'Щёлкните по строке, чтобы открыть пару. Пара закончена, когда она отмечена «готово» и все её точки сверены или убраны, или когда отмечено «общих участков нет».', todoNone: 'Все пары закончены.',
    tdNotStarted: 'не начата: точек для проверки {0}', tdNoPts: 'не начата: точек нет. Поставьте их (Ctrl+щелчок) или выберите «общих участков нет»', tdWork: 'в работе: сверено точек {0}, не сверено {1}', tdAllOk: 'все точки сверены ({0}), но пара не отмечена «готово»',
    tdDoneNew: 'отмечена «готово», но не сверено точек: {0}', tdDoneFew: 'отмечена «готово», но сверено точек: {0}. Для масштаба нужно не меньше 3', tdSkip: 'отложена: отмечена «пропустить»',
    tdNone: 'отмечено «общих участков нет», но автоматически найдено общих точек: {0}. Сверьте точки пары или уберите их', tdNoneOk: 'отмечено «общих участков нет», но сверено точек: {0}',
    helpTitle: 'Как работать',
    helpIntro: 'Каждая контрольная точка — одно место на земле, отмеченное на двух снимках. Смотрите на оба окна: крестики должны стоять на одном и том же месте одного и того же камня. Если так — нажмите <kbd>Enter</kbd>. Если нет — передвиньте один из крестиков. Точки, которые нельзя сверить (вода, водоросли, сдвинутое бревно), убирайте клавишей <kbd>Del</kbd>. Достаточно 6–12 сверенных точек, разбросанных по всему лежбищу. Если между полётами прошло много времени, водоросли и трава выглядят по-другому: включите рельеф (<kbd>R</kbd>) и сверяйте по форме камней. Если исходные точки стоят не на своих местах, поставьте одну из них верно: дальше окна двигаются по точкам, которые вы сверили или передвинули, и каждая следующая точка показывается там, где она должна стоять.',
    help: [['Enter', 'точка верна; перейти к следующей'], ['Del', 'убрать точку (ещё раз — вернуть)'], ['тянуть крестик', 'передвинуть точку'], ['правая кнопка', 'поставить выбранную точку сюда'], ['стрелки', 'сдвинуть точку на один пиксель экрана (с Shift — на пять) в окне под курсором'],
      ['Ctrl+щелчок', 'новая точка здесь; её пара на другом снимке рассчитана, проверьте её'], ['L', 'окна двигаются раздельно / вместе. Пока окна раздельно, новая точка ставится двумя Ctrl+щелчками: по камню в одном окне, потом по тому же камню в другом'], ['N', 'новая точка в центрах обоих окон'], ['Пробел (держать)', 'показать другой снимок в окне под курсором: если точка верна, картинка у крестика не прыгает'],
      ['R', 'снимок / рельеф с отмывкой'], ['H', 'скрыть / показать метки'], ['колесо', 'приблизить, отдалить'], ['тянуть снимок', 'двигать оба окна; с Shift — только одно (так же на маленькой карте). При «окна раздельно» — наоборот'], ['Tab, Shift+Tab', 'следующая / предыдущая точка'], ['C', 'выбранная точка в центр'], ['F', 'весь снимок'],
      ['PageDown, PageUp', 'следующая / предыдущая пара'], ['U', 'список незаконченных пар'], ['Ctrl+Z', 'отменить'], ['Ctrl+S', 'сохранить результат']],
    helpEnd: 'Маленькая карта в углу показывает весь снимок; щёлкните по ней, чтобы перейти. Кружок в другом окне показывает, где находится курсор.', close: 'Закрыть'
  }
};
let ui = {}; try { ui = JSON.parse(localStorage.getItem(KEY + 'ui')) || {}; } catch (e) { ui = {}; }
let lang = ui.lang || D.lang || ((navigator.language || 'en').toLowerCase().startsWith('ru') ? 'ru' : 'en'); if (!TXT[lang]) lang = 'en';
function t(k) { let s = TXT[lang][k]; if (s === undefined) s = TXT.en[k]; if (s === undefined) return k; for (let i = 1; i < arguments.length; i++) s = s.split('{' + (i - 1) + '}').join(arguments[i]); return s; }
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const fx = (v, n) => (v === null || v === undefined || !isFinite(v)) ? '–' : v.toFixed(n);
const pct = v => (v >= 0 ? '+' : '−') + Math.abs(v).toFixed(1) + '%';

/* ------------------------------------------------------------------ state */
const ST = {};                                                    // pair id -> {pts, status, note}
function fresh(p) { return {pts: p.pts.map((q, i) => ({id: i + 1, a: [q[0], q[1]], b: [q[2], q[3]], st: 'new', src: q[4] === 3 ? 'pred' : 'auto', kind: q[4], moved: false})), status: '', note: ''}; }
function okState(s) { return s && Array.isArray(s.pts) && s.pts.every(p => p && Array.isArray(p.a) && Array.isArray(p.b) && isFinite(p.a[0] + p.a[1] + p.b[0] + p.b[1])); }
for (const p of PAIRS) {                                         // work of this sitting (kept by the browser), else the result saved before (from the plugin), else the first points
  let s = null; try { s = JSON.parse(localStorage.getItem(KEY + p.id)); } catch (e) { s = null; }
  ST[p.id] = okState(s) ? s : (D.state && okState(D.state[p.id]) ? JSON.parse(JSON.stringify(D.state[p.id])) : fresh(p));
}
let cur = PAIRS.find(p => p.id === ui.cur) || PAIRS[0], S = ST[cur.id], sel = null, TT = null, FIT = {ok: null, all: null};
const V = {z: ui.z > 0.02 && ui.z < 40 ? ui.z : 2.5, f: 1, A: [0, 0], B: [0, 0]}; // z: screen pixels per pixel of the left image; f: zoom of the right window against the left one (1 while the windows move together); centres of both windows in image pixels
let layer = 'o', showMarks = true, showSeals = true, blink = false, act = 'B', ghost = null, drag = null, undo = [], nudgeT = 0, backView = null, frame = 0, need = false;
/* free: the windows move separately (the user looks for the same rock in each); autoFree: the page switched it on itself, because the pair has no points yet;
   pending: a new point put in one window only, {id, side that still waits for its Ctrl+click} */
let free = false, autoFree = false, pending = null;
/* tied: the two windows follow only the points the user has checked or put by hand, because the points he has not touched do not agree with them.
   FAR, m: how far a point may stand from the place the other points give it. NOISE, m: usual misfit of a right point.
   LAM, m2: while points are few or close together (their spread is below LAM), scale and turn come mostly from the first placing of the pair */
let tied = false; const FAR = 1, NOISE = 0.3, LAM = 25;
function store() { try { localStorage.setItem(KEY + cur.id, JSON.stringify(S)); } catch (e) { /* storage is full or closed: the result file still works */ } }
function storeUi() { try { localStorage.setItem(KEY + 'ui', JSON.stringify({cur: cur.id, z: V.z, lang: lang})); } catch (e) { /* same */ } }
const pt = id => S.pts.find(p => p.id === id) || null;
const live = () => S.pts.filter(p => p.st !== 'del');
const fitted = () => S.pts.filter(p => p.st !== 'del' && !(pending && pending.id === p.id));   // a point that waits for its second half is not used yet
const trusted = () => cur.src === 'auto' || (!cur.src && !!cur.auto);                          // the placing of the pair comes from automatic points
const sure = p => p.st === 'ok' || !!p.moved;                                                  // a point the user has checked (Enter) or put by hand

/* ------------------------------------------------------------------ similarity transform, metres from the corner of each image */
function fitSim(P, Q) {
  const n = P.length; if (n < 2) return null;
  let mpx = 0, mpy = 0, mqx = 0, mqy = 0; for (let i = 0; i < n; i++) { mpx += P[i][0]; mpy += P[i][1]; mqx += Q[i][0]; mqy += Q[i][1]; } mpx /= n; mpy /= n; mqx /= n; mqy /= n;
  let sr = 0, si = 0, sp = 0; for (let i = 0; i < n; i++) { const px = P[i][0] - mpx, py = P[i][1] - mpy, qx = Q[i][0] - mqx, qy = Q[i][1] - mqy; sr += px * qx + py * qy; si += px * qy - py * qx; sp += px * px + py * py; }
  if (sp < 1e-6) return null;
  const ar = sr / sp, ai = si / sp, tx = mqx - (ar * mpx - ai * mpy), ty = mqy - (ai * mpx + ar * mpy), res = []; let ss = 0;
  for (let i = 0; i < n; i++) { const r = Math.hypot(ar * P[i][0] - ai * P[i][1] + tx - Q[i][0], ai * P[i][0] + ar * P[i][1] + ty - Q[i][1]); res.push(r); ss += r * r; }
  return {ar: ar, ai: ai, tx: tx, ty: ty, scale: Math.hypot(ar, ai), rot: Math.atan2(ai, ar), n: n, res: res, rms: Math.sqrt(ss / n), se: n >= 3 ? Math.sqrt(ss / (2 * n - 4) / sp) : null};
}
function fitOf(list) { const A = N[cur.a], B = N[cur.b]; return fitSim(list.map(p => [p.a[0] * A.res, p.a[1] * A.res]), list.map(p => [p.b[0] * B.res, p.b[1] * B.res])); }
function miss(T, p) { const A = N[cur.a], B = N[cur.b], x = p.a[0] * A.res, y = p.a[1] * A.res; return Math.hypot(T.ar * x - T.ai * y + T.tx - p.b[0] * B.res, T.ai * x + T.ar * y + T.ty - p.b[1] * B.res); }   // metres from the right mark of a point to the place the transform gives to its left mark
function simOf(list) {
  /* the transform through the points of the list. One point gives the shift only; the more points and the wider they lie, the more of scale and turn is their own
     (until then scale and turn are pulled to those of the first placing of the pair). n, cx, cy, sxx: number of points, their centre and their spread on the left image, m and m2 */
  const A = N[cur.a], B = N[cur.b], a = cur.T0, n = list.length; let cx = 0, cy = 0, ux = 0, uy = 0, sxx = 0, sr = 0, si = 0;
  for (const p of list) { cx += p.a[0] * A.res / n; cy += p.a[1] * A.res / n; ux += p.b[0] * B.res / n; uy += p.b[1] * B.res / n; }
  for (const p of list) { const x = p.a[0] * A.res - cx, y = p.a[1] * A.res - cy, u = p.b[0] * B.res - ux, v = p.b[1] * B.res - uy; sxx += x * x + y * y; sr += x * u + y * v; si += x * v - y * u; }
  const ar = (sr + LAM * a[0]) / (sxx + LAM), ai = (si + LAM * a[1]) / (sxx + LAM);
  return {ar: ar, ai: ai, tx: ux - (ar * cx - ai * cy), ty: uy - (ai * cx + ar * cy), scale: Math.hypot(ar, ai), rot: Math.atan2(ai, ar), n: n, cx: cx, cy: cy, sxx: sxx};
}
function apart(F, p) {
  /* does the point stand too far from the place that the transform F of other points gives it? The limit is FAR; it grows when those points are too few, or lie too close together, to tell the place at this distance */
  const A = N[cur.a], dx = p.a[0] * A.res - F.cx, dy = p.a[1] * A.res - F.cy;
  return miss(F, p) > Math.max(FAR, 3 * NOISE * Math.sqrt(1 + 1 / F.n + (dx * dx + dy * dy) / (F.sxx + LAM)));
}
function refit() {
  const A = N[cur.a], B = N[cur.b], lv = fitted(); FIT.all = fitOf(lv); FIT.ok = fitOf(S.pts.filter(p => p.st === 'ok'));
  let T = FIT.all && FIT.all.scale > 0.2 && FIT.all.scale < 5 ? FIT.all : null;
  /* do the points the user has not touched agree with the points he is sure of (checked or put by hand)? Each of the two sets is the judge of the other one:
     a sure point far from the place the untouched points give it, or an untouched point far from the place the sure points give it.
     If they do not agree, the untouched points are the wrong ones, and the windows follow the sure points only */
  const tr = lv.filter(sure), un = lv.filter(p => !sure(p)); tied = false;
  if (tr.length && un.length) {
    const ft = simOf(tr), fu = simOf(un);
    if (ft.scale > 0.2 && ft.scale < 5 && (tr.some(p => apart(fu, p)) || un.some(p => apart(ft, p)))) { tied = true; T = ft; }
  }
  if (!T) { const a = cur.T0; T = {ar: a[0], ai: a[1], tx: a[2], ty: a[3], scale: Math.hypot(a[0], a[1]), rot: Math.atan2(a[1], a[0])};
    if (lv.length) { const p = lv[0], x = p.a[0] * A.res, y = p.a[1] * A.res; T.tx = p.b[0] * B.res - (T.ar * x - T.ai * y); T.ty = p.b[1] * B.res - (T.ai * x + T.ar * y); } }
  TT = T;
}
function lone() {
  /* the windows are tied to one point only, it was moved but not confirmed (Enter), and the untouched points agree with each other: most likely this point was moved by accident */
  if (!tied) return null; const lv = fitted(), tr = lv.filter(sure), un = lv.filter(p => !sure(p)); if (tr.length !== 1 || tr[0].st === 'ok' || un.length < 3) return null;
  const F = fitOf(un); return F && F.rms < FAR ? {p: tr[0], off: miss(F, tr[0]), n: un.length} : null;
}
const firstOf = p => p.src !== 'user' && cur.pts && cur.pts[p.id - 1] ? cur.pts[p.id - 1] : null;   // the place where the page has put the point first
function loneHtml() { const l = lone(); if (!l) return ''; return '<div style="margin-top:6px">' + esc(t('pLone', l.p.id, l.off.toFixed(l.off < 10 ? 1 : 0), l.n)) + (firstOf(l.p) ? '<br><button id="bBack" style="margin-top:6px">' + esc(t('bBack', l.p.id)) + '</button>' : '') + '</div>'; }
function putBack() { const l = lone(), q = l && firstOf(l.p); if (!q) return; snap(); l.p.a = [q[0], q[1]]; l.p.b = [q[2], q[3]]; l.p.moved = false; l.p.st = 'new'; sel = l.p.id; changed(); }
function a2b(p) { const A = N[cur.a], B = N[cur.b], x = p[0] * A.res, y = p[1] * A.res; return [(TT.ar * x - TT.ai * y + TT.tx) / B.res, (TT.ai * x + TT.ar * y + TT.ty) / B.res]; }
function b2a(q) { const A = N[cur.a], B = N[cur.b], x = q[0] * B.res - TT.tx, y = q[1] * B.res - TT.ty, d = TT.ar * TT.ar + TT.ai * TT.ai; return [(TT.ar * x + TT.ai * y) / d / A.res, (-TT.ai * x + TT.ar * y) / d / A.res]; }
const nodeOf = side => N[side === 'A' ? cur.a : cur.b];
const inside = (p, nd) => p[0] >= 0 && p[1] >= 0 && p[0] <= nd.W && p[1] <= nd.H;
const clampTo = (p, nd) => [Math.min(nd.W, Math.max(0, p[0])), Math.min(nd.H, Math.max(0, p[1]))];

/* ------------------------------------------------------------------ windows */
const PN = {A: {side: 'A', cv: $('cvA'), bd: $('bdA'), pane: $('paneA'), w: 10, h: 10, dpr: 1, mini: null}, B: {side: 'B', cv: $('cvB'), bd: $('bdB'), pane: $('paneB'), w: 10, h: 10, dpr: 1, mini: null}};
function viewOf(side) {
  if (side === 'A') return {cx: V.A[0], cy: V.A[1], z: V.z, rot: 0, cos: 1, sin: 0};
  const A = N[cur.a], B = N[cur.b], rot = -TT.rot; return {cx: V.B[0], cy: V.B[1], z: V.z * V.f / (TT.scale * A.res / B.res), rot: rot, cos: Math.cos(rot), sin: Math.sin(rot)};
}
function toScreen(v, P, p) { const dx = p[0] - v.cx, dy = p[1] - v.cy; return [P.w / 2 + v.z * (v.cos * dx - v.sin * dy), P.h / 2 + v.z * (v.sin * dx + v.cos * dy)]; }
function toImage(v, P, s) { const dx = (s[0] - P.w / 2) / v.z, dy = (s[1] - P.h / 2) / v.z; return [v.cx + v.cos * dx + v.sin * dy, v.cy - v.sin * dx + v.cos * dy]; }
function shownView(side) {
  /* the view really drawn in the window: its own image, or (Space held) the other image put so that the chosen point stays where it is */
  const P = PN[side], v = viewOf(side); if (!(blink && act === side)) return {side: side, v: v};
  const o = side === 'A' ? 'B' : 'A', vo = viewOf(o), p = sel !== null ? pt(sel) : null;
  if (p) { const s = toScreen(v, P, side === 'A' ? p.a : p.b), m = o === 'A' ? p.a : p.b, dx = (s[0] - P.w / 2) / vo.z, dy = (s[1] - P.h / 2) / vo.z; vo.cx = m[0] - (vo.cos * dx + vo.sin * dy); vo.cy = m[1] - (-vo.sin * dx + vo.cos * dy); }
  return {side: o, v: vo};
}
function fits() { const A = N[cur.a], B = N[cur.b]; return [Math.min(PN.A.w / A.W, PN.A.h / A.H), Math.min(PN.B.w / B.W, PN.B.h / B.H) * TT.scale * A.res / B.res]; }   // zoom at which the left / the right image fits its window
function fitZoom() { const f = fits(); return Math.max(0.01, Math.min(f[0], f[1]) * 0.95); }
function centreOn(id) {
  /* both windows on the point. While the windows are tied to the user's points, a point he has not touched is shown differently:
     the left window on its mark, the right window on the same ground by his points - the place where the right mark must stand */
  const p = pt(id); if (!p) return; V.A = p.a.slice(); V.B = tied && p.st !== 'del' && !sure(p) && !(pending && pending.id === p.id) ? a2b(p.a) : p.b.slice();
}
function wholeImage() {
  /* the smaller of the two images fills its window; the other one shows the same ground */
  const A = N[cur.a], B = N[cur.b], f = fits();
  if (free) { V.A = [A.W / 2, A.H / 2]; V.B = [B.W / 2, B.H / 2]; V.z = Math.max(0.01, f[0] * 0.95); V.f = f[1] / f[0]; return; }   // each image fills its own window
  if (f[1] > f[0]) { V.B = [B.W / 2, B.H / 2]; V.A = b2a(V.B); } else { V.A = [A.W / 2, A.H / 2]; V.B = a2b(V.A); }
  V.z = Math.max(0.01, Math.max(f[0], f[1]) * 0.95);
}
function panBy(side, dx, dy, only) {
  for (const s of (only ? [side] : ['A', 'B'])) { const v = viewOf(s), c = s === 'A' ? V.A : V.B; c[0] -= (v.cos * dx + v.sin * dy) / v.z; c[1] -= (-v.sin * dx + v.cos * dy) / v.z; }
}
function setFree(on, auto) {
  /* the windows move separately (on) or together; together again: the window under the cursor stays, the other one shows the same ground */
  autoFree = !!(on && auto); if (free === on) return; free = on; $('cbFree').checked = on;
  if (!on) { if (act === 'B') { V.z = Math.min(24, Math.max(0.01, V.z * V.f)); V.A = b2a(V.B); } else V.B = a2b(V.A); V.f = 1; }
  ghost = null; pairInfo(); redraw();
}
function zoomAt(P, sx, sy, f) {
  if (free) {                                                      // only the window under the cursor
    const s = P.side, v = viewOf(s), nd = nodeOf(s), lo = Math.max(0.004, Math.min(P.w / nd.W, P.h / nd.H) * 0.5), z1 = Math.min(24, Math.max(Math.min(lo, v.z), v.z * f)); f = z1 / v.z; if (f === 1) return;
    const c = s === 'A' ? V.A : V.B, k = (1 - 1 / f) / v.z, px = sx - P.w / 2, py = sy - P.h / 2; c[0] += (v.cos * px + v.sin * py) * k; c[1] += (-v.sin * px + v.cos * py) * k;
    if (s === 'A') { V.z *= f; V.f /= f; } else V.f *= f; storeUi(); return;
  }
  const z2 = Math.min(24, Math.max(fitZoom() * 0.5, V.z * f)); f = z2 / V.z; if (f === 1) return; const ox = sx - P.w / 2, oy = sy - P.h / 2;
  for (const s of ['A', 'B']) { const v = viewOf(s), c = s === 'A' ? V.A : V.B, k = (1 - 1 / f) / v.z; c[0] += (v.cos * ox + v.sin * oy) * k; c[1] += (-v.sin * ox + v.cos * oy) * k; }
  V.z = z2; storeUi();
}

/* ------------------------------------------------------------------ tiles */
const TC = new Map();
function tile(id, kind, l, tx, ty, ask) {
  const k = id + '/' + kind + '/' + l + '/' + tx + '_' + ty; let e = TC.get(k);
  if (!e) { if (!ask) return null; const im = new Image(); e = {im: im, ok: false, used: frame}; im.decoding = 'async'; im.onload = () => { e.ok = true; redraw(); }; im.src = 'tiles/' + k + '.jpg'; TC.set(k, e); if (TC.size > 460) prune(); }
  e.used = frame; return e.ok ? e.im : null;
}
function prune() { const a = Array.from(TC.entries()).sort((x, y) => x[1].used - y[1].used); for (let i = 0; i < a.length - 320; i++) { a[i][1].im.onload = null; if (!a[i][1].ok) a[i][1].im.src = ''; TC.delete(a[i][0]); } }
function drawNode(ctx, P, nd, v) {
  const rel = layer === 'r' && nd.r && nd.r.length, levels = rel ? nd.r : nd.o, kind = rel ? 'r' : 'o', d = P.dpr;
  ctx.setTransform(d * v.z * v.cos, d * v.z * v.sin, -d * v.z * v.sin, d * v.z * v.cos, d * (P.w / 2 - v.z * (v.cos * v.cx - v.sin * v.cy)), d * (P.h / 2 - v.z * (v.sin * v.cx + v.cos * v.cy)));
  ctx.imageSmoothingEnabled = v.z * d < 6; ctx.imageSmoothingQuality = 'medium';
  const c = [[0, 0], [P.w, 0], [0, P.h], [P.w, P.h]].map(s => toImage(v, P, s)), x0 = Math.min(c[0][0], c[1][0], c[2][0], c[3][0]), x1 = Math.max(c[0][0], c[1][0], c[2][0], c[3][0]), y0 = Math.min(c[0][1], c[1][1], c[2][1], c[3][1]), y1 = Math.max(c[0][1], c[1][1], c[2][1], c[3][1]);
  const want = Math.log2(1 / (v.z * d)) + 0.4; let li = 0; for (let i = 0; i < levels.length; i++) if (levels[i].l <= want) li = i;
  for (let i = levels.length - 1; i >= li; i--) {                                   // coarse levels first: they show while the sharp tiles are loading
    const L = levels[i], f = Math.pow(2, L.l), ts = TILE * f, ask = i === li || i === levels.length - 1, ov = 0.6 / (v.z * d);
    const tx0 = Math.max(0, Math.floor(x0 / ts)), tx1 = Math.min(L.nx - 1, Math.floor(x1 / ts)), ty0 = Math.max(0, Math.floor(y0 / ts)), ty1 = Math.min(L.ny - 1, Math.floor(y1 / ts));
    for (let ty = ty0; ty <= ty1; ty++) for (let tx = tx0; tx <= tx1; tx++) {
      if (L.ex.charAt(ty * L.nx + tx) !== '1') continue; const im = tile(nd.id, kind, L.l, tx, ty, ask); if (im) ctx.drawImage(im, tx * ts, ty * ts, im.naturalWidth * f + ov, im.naturalHeight * f + ov);
    }
  }
  return {noRelief: layer === 'r' && !rel, empty: x1 < 0 || y1 < 0 || x0 > nd.W || y0 > nd.H};
}

/* ------------------------------------------------------------------ drawing */
const COL = {new: '#ffd60a', ok: '#34c759', del: '#9a9aa0', pred: '#ff9f0a', part: '#bf5af2'};
const colOf = p => p.st === 'del' ? COL.del : (p.st === 'ok' ? COL.ok : (p.src === 'pred' && !p.moved ? COL.pred : COL.new));
function cross(ctx, x, y, col, big, label, dead) {
  const r = big ? 19 : 11, g = big ? 6 : 4;
  for (const st of [[3.4, 'rgba(0,0,0,.8)'], [1.5, col]]) {
    ctx.lineWidth = st[0]; ctx.strokeStyle = st[1]; ctx.beginPath();
    if (dead) { ctx.moveTo(x - 6, y - 6); ctx.lineTo(x + 6, y + 6); ctx.moveTo(x + 6, y - 6); ctx.lineTo(x - 6, y + 6); }
    else { ctx.moveTo(x - r, y); ctx.lineTo(x - g, y); ctx.moveTo(x + g, y); ctx.lineTo(x + r, y); ctx.moveTo(x, y - r); ctx.lineTo(x, y - g); ctx.moveTo(x, y + g); ctx.lineTo(x, y + r); }
    ctx.stroke(); if (big && !dead) { ctx.beginPath(); ctx.arc(x, y, 27, 0, 6.2832); ctx.stroke(); }
  }
  if (label) { ctx.font = (big ? 'bold 14px' : '12px') + ' "Segoe UI", Arial, sans-serif'; ctx.lineWidth = 3; ctx.strokeStyle = 'rgba(0,0,0,.85)'; ctx.strokeText(label, x + 9, y - 9); ctx.fillStyle = col; ctx.fillText(label, x + 9, y - 9); }
}
function drawMini(ctx, P, side, v) {
  const nd = nodeOf(side), top = nd.o[nd.o.length - 1], f = Math.pow(2, top.l), mw = nd.W / f, mh = nd.H / f, s = Math.min(MINI / mw, MINI / mh), w = mw * s, h = mh * s, x0 = 8, y0 = P.h - h - 8, k = s / f;
  P.mini = {x0: x0, y0: y0, w: w, h: h, k: k}; ctx.fillStyle = 'rgba(16,16,16,.9)'; ctx.fillRect(x0 - 2, y0 - 2, w + 4, h + 4);
  const im = tile(nd.id, 'o', top.l, 0, 0, true); if (im) ctx.drawImage(im, 0, 0, Math.min(mw, im.naturalWidth), Math.min(mh, im.naturalHeight), x0, y0, Math.min(mw, im.naturalWidth) * s, Math.min(mh, im.naturalHeight) * s);
  ctx.save(); ctx.beginPath(); ctx.rect(x0, y0, w, h); ctx.clip();
  if (showSeals && nd.sealpts) { ctx.fillStyle = '#5ac8fa'; for (const q of nd.sealpts) ctx.fillRect(x0 + q[0] * k - 1, y0 + q[1] * k - 1, 2, 2); }
  if (showMarks && cur.parts) { const o = side === 'A' ? 0 : 2; ctx.fillStyle = COL.part; for (const pr of cur.parts) for (const q of pr.pts) ctx.fillRect(x0 + q[o] * k - 1, y0 + q[o + 1] * k - 1, 2, 2); }
  if (showMarks && nd.rods) { ctx.fillStyle = '#fff'; for (const q of nd.rods) ctx.fillRect(x0 + (q[0] + q[2]) / 2 * k - 1, y0 + (q[1] + q[3]) / 2 * k - 1, 2, 2); }
  if (showMarks) for (const p of S.pts) { if (p.st === 'del') continue; const m = side === 'A' ? p.a : p.b; ctx.fillStyle = colOf(p); ctx.beginPath(); ctx.arc(x0 + m[0] * k, y0 + m[1] * k, p.id === sel ? 4.5 : 3, 0, 6.2832); ctx.fill(); if (p.id === sel) { ctx.strokeStyle = '#fff'; ctx.lineWidth = 1.2; ctx.stroke(); } }
  const q = [[0, 0], [P.w, 0], [P.w, P.h], [0, P.h]].map(c => toImage(v, P, c)); ctx.strokeStyle = '#fff'; ctx.lineWidth = 1.3; ctx.beginPath(); q.forEach((c, i) => { const X = x0 + c[0] * k, Y = y0 + c[1] * k; if (i) ctx.lineTo(X, Y); else ctx.moveTo(X, Y); }); ctx.closePath(); ctx.stroke();
  ctx.restore(); ctx.strokeStyle = 'rgba(255,255,255,.35)'; ctx.lineWidth = 1; ctx.strokeRect(x0 - 0.5, y0 - 0.5, w + 1, h + 1);
}
function drawBar(ctx, P, nd, v) {
  let len = 1; for (const m of [0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100]) { len = m; if (m / nd.res * v.z >= 70) break; }
  const px = len / nd.res * v.z, x1 = P.w - 12, x0 = x1 - px, y = P.h - 14, txt = (len < 1 ? Math.round(len * 100) + ' ' + t('cm') : len + ' ' + t('m'));
  for (const st of [[4, 'rgba(0,0,0,.8)'], [2, '#fff']]) { ctx.lineWidth = st[0]; ctx.strokeStyle = st[1]; ctx.beginPath(); ctx.moveTo(x0, y - 4); ctx.lineTo(x0, y); ctx.lineTo(x1, y); ctx.lineTo(x1, y - 4); ctx.stroke(); }
  ctx.font = '12px "Segoe UI", Arial, sans-serif'; ctx.textAlign = 'right'; ctx.lineWidth = 3; ctx.strokeStyle = 'rgba(0,0,0,.85)'; ctx.strokeText(txt, x1, y - 8); ctx.fillStyle = '#fff'; ctx.fillText(txt, x1, y - 8); ctx.textAlign = 'left';
}
function drawPanel(side) {
  const P = PN[side], ctx = P.cv.getContext('2d'), sh = shownView(side), v = sh.v, nd = nodeOf(sh.side), swapped = sh.side !== side;
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.fillStyle = '#282828'; ctx.fillRect(0, 0, P.cv.width, P.cv.height);
  const info = drawNode(ctx, P, nd, v); ctx.setTransform(P.dpr, 0, 0, P.dpr, 0, 0);
  if (showSeals && nd.sealpts && v.z > 0.25) { const r = Math.max(3, 0.35 / nd.res * v.z); ctx.lineWidth = 1.2; ctx.strokeStyle = 'rgba(90,200,250,.9)'; for (const q of nd.sealpts) { const s = toScreen(v, P, q); if (s[0] < -r || s[1] < -r || s[0] > P.w + r || s[1] > P.h + r) continue; ctx.beginPath(); ctx.arc(s[0], s[1], r, 0, 6.2832); ctx.stroke(); } }
  if (showMarks && !swapped) {                                                      // rods of the flight; control points of the other parts of the site
    if (nd.rods) for (const st of [[3.6, 'rgba(0,0,0,.75)'], [1.4, '#fff']]) { ctx.lineWidth = st[0]; ctx.strokeStyle = st[1]; ctx.beginPath(); for (const q of nd.rods) { const a = toScreen(v, P, [q[0], q[1]]), b = toScreen(v, P, [q[2], q[3]]); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); } ctx.stroke(); }
    if (cur.parts) { const o = sh.side === 'A' ? 0 : 2; ctx.fillStyle = COL.part; ctx.strokeStyle = 'rgba(0,0,0,.8)'; ctx.lineWidth = 1;
      for (const pr of cur.parts) for (const q of pr.pts) { const s = toScreen(v, P, [q[o], q[o + 1]]); if (s[0] < -6 || s[1] < -6 || s[0] > P.w + 6 || s[1] > P.h + 6) continue; ctx.beginPath(); ctx.arc(s[0], s[1], 3.2, 0, 6.2832); ctx.fill(); ctx.stroke(); } }
  }
  if (showMarks) {
    const key = sh.side === 'A' ? 'a' : 'b';
    for (const p of S.pts) { if (p.id === sel || (swapped && p.id !== sel)) continue; const s = toScreen(v, P, p[key]); if (s[0] < -40 || s[1] < -40 || s[0] > P.w + 40 || s[1] > P.h + 40) continue; cross(ctx, s[0], s[1], colOf(p), false, String(p.id), p.st === 'del'); }
    const p = sel !== null ? pt(sel) : null; if (p) { const s = toScreen(v, P, p[key]); cross(ctx, s[0], s[1], colOf(p), true, String(p.id), false); }
  }
  if (ghost && ghost.side !== side && !drag && !free) { const x = P.w / 2 + ghost.ox, y = P.h / 2 + ghost.oy; ctx.lineWidth = 3; ctx.strokeStyle = 'rgba(0,0,0,.7)'; ctx.beginPath(); ctx.arc(x, y, 9, 0, 6.2832); ctx.stroke(); ctx.lineWidth = 1.3; ctx.strokeStyle = '#fff'; ctx.beginPath(); ctx.arc(x, y, 9, 0, 6.2832); ctx.stroke(); }
  drawMini(ctx, P, side, viewOf(side)); drawBar(ctx, P, nd, v);
  let aside = '';   // the chosen point is one the user has not touched, and its right mark is far from the place his points give it (or out of the window): say so in the right window
  if (tied && !swapped && side === 'B' && sel !== null && !info.empty) { const p = pt(sel);
    if (p && p.st !== 'del' && !sure(p) && !(pending && pending.id === p.id)) { const off = miss(TT, p), s = toScreen(v, P, p.b); if (off > FAR || ((s[0] < 0 || s[1] < 0 || s[0] > P.w || s[1] > P.h) && off > 0.1)) aside = t('aside', p.id, fx(off, 1)); } }
  const msg = swapped ? t('other') : (pending && pending.side === side ? t('putHere') : (aside || (info.empty ? t('empty') : (info.noRelief ? t('noRelief') : '')))); P.bd.textContent = msg; P.bd.classList.toggle('on', !!msg);
}
function redraw() { if (need) return; need = true; requestAnimationFrame(() => { need = false; frame++; drawPanel('A'); drawPanel('B'); }); }
function resize() {
  for (const s of ['A', 'B']) { const P = PN[s], r = P.cv.getBoundingClientRect(); P.dpr = window.devicePixelRatio || 1; P.w = Math.max(10, r.width); P.h = Math.max(10, r.height); P.cv.width = Math.round(P.w * P.dpr); P.cv.height = Math.round(P.h * P.dpr); }
  redraw();
}

/* ------------------------------------------------------------------ side panel */
function nodeTitle(nd, name) { if (nd.title) return nd.title; if (!nd.date) return name; return nd.date + ' ' + nd.time + ' · ' + nd.uas + ' · ' + nd.height + ' ' + t('m') + (nd.part ? ' · ' + t('part') + ' ' + nd.part : '') + (nd.variant ? ' · ' + nd.variant : ''); }
function nodeShort(nd, name) { if (nd.title) return nd.title; if (!nd.date) return name; return nd.date + ' ' + nd.time + ' ' + nd.uas + (nd.part ? '/' + nd.part : '') + (nd.variant ? ' ' + nd.variant : ''); }
/* what a pair still needs from the user: [text key, numbers], or null when the pair is finished.
   Finished: "done" with every point checked or removed and 3 or more checked; "no common ground", unless points say otherwise
   (checked points, or automatic points still standing in the pair) */
function todoOf(p) {
  const s = ST[p.id], lv = s.pts.filter(q => q.st !== 'del'), ok = lv.filter(q => q.st === 'ok').length, nw = lv.length - ok;
  if (s.status === 'skip') return ['tdSkip'];
  if (s.status === 'none') return ok ? ['tdNoneOk', ok] : (nw && p.auto && p.auto.n && !p.bad_auto ? ['tdNone', p.auto.n] : null);
  if (s.status === 'done') return nw ? ['tdDoneNew', nw] : (ok < 3 ? ['tdDoneFew', ok] : null);
  if (!s.pts.some(q => q.st !== 'new' || q.moved)) return lv.length ? ['tdNotStarted', lv.length] : ['tdNoPts'];
  return nw || ok < 3 ? ['tdWork', ok, nw] : ['tdAllOk', ok];
}
const todoText = r => t.apply(null, r), TD_NOTE = {tdAllOk: 1, tdDoneNew: 1, tdDoneFew: 1, tdNone: 1, tdNoneOk: 1};   // TD_NOTE: states that are easy to overlook; the page says them by the status of the pair
function pairMark(p) { const s = ST[p.id]; if ((s.status === 'done' || s.status === 'none') && todoOf(p)) return '!'; if (s.status === 'done') return '✓'; if (s.status === 'none' || s.status === 'skip') return '—'; return s.pts.some(q => q.st !== 'new' || q.moved) ? '…' : '·'; }
function pairText(p) { const g = p.group ? ' [' + t('g' + p.group) + ']' : ''; return pairMark(p) + ' ' + (p.haulout ? p.haulout + ' · ' : '') + nodeShort(N[p.a], p.a) + ' → ' + nodeShort(N[p.b], p.b) + g; }
function fillPairs() {
  const sl = $('pairSel'); sl.innerHTML = ''; let grp = null, last = null;
  for (const p of PAIRS) { if (p.haulout !== last) { grp = document.createElement('optgroup'); grp.label = p.haulout || ''; sl.appendChild(grp); last = p.haulout; } const o = document.createElement('option'); o.value = p.id; o.textContent = pairText(p); (grp || sl).appendChild(o); }
  sl.value = cur.id; let done = 0, okp = 0; for (const p of PAIRS) { const s = ST[p.id]; if (s.status === 'done') done++; okp += s.pts.filter(q => q.st === 'ok').length; } $('progress').textContent = t('prog', done, PAIRS.length, okp);
  const td = PAIRS.filter(todoOf).length, b = $('btnTodo'); b.textContent = t('todoBtn', td); b.style.display = td && PAIRS.length > 1 ? '' : 'none';
}
function caps() {
  for (const s of ['A', 'B']) { const name = s === 'A' ? cur.a : cur.b, nd = N[name]; let sub = nd.sub !== undefined ? nd.sub : name;
    if (nd.k) sub += (sub ? ' · ' : '') + (nd.nrods ? (s === 'A' ? t('kRods', fx(nd.k, 3), nd.nrods, fx(nd.sd, 3)) : t('kRodsShort', fx(nd.k, 3))) : t('kPlain', fx(nd.k, 3)));
    $('cap' + s).innerHTML = '<span class="who">' + esc(t('cap' + s)) + '</span><span class="ttl">' + esc(nodeTitle(nd, name)) + '</span><span class="sub">' + esc(sub) + '</span>'; $('cap' + s).title = nd.title || name; PN[s].pane.classList.toggle('act', act === s); }
}
function numbers() {
  const A = N[cur.a], B = N[cur.b], fo = FIT.ok, fa = FIT.all, rows = [], row = (a, b, c) => rows.push('<tr' + (c ? ' class="' + c + '"' : '') + '><td>' + a + '</td><td>' + b + '</td></tr>');
  const use = fo && fo.n >= 3 ? fo : null;
  row(esc(t('byOk', fo ? fo.n : S.pts.filter(p => p.st === 'ok').length)), use ? fx(use.scale, 4) + (use.se !== null ? ' ± ' + fx(use.se, 4) : '') : '<span class="note">' + esc(t('need')) + '</span>', 'big');
  row(esc(t('byAll', fa ? fa.n : live().length)), fa ? fx(fa.scale, 4) : '–', 'dim');
  if (cur.auto) row(esc(t('byAuto', cur.auto.n)), fx(cur.auto.scale, 4), 'dim');
  if (use) row(esc(t('rms')), fx(use.rms * 100, 1) + ' ' + t('cm') + ' · ' + t('rot') + ' ' + fx(use.rot * 180 / Math.PI, 2) + t('deg'), 'dim');
  if (A.k) {
    row(esc(t('kA')), fx(A.k, 3), 'sep');
    if (use) { const kb = A.k * use.scale, d = (kb - 1) * 100; row(esc(t('kB')), fx(A.k, 3) + ' × ' + fx(use.scale, 4) + ' = ' + fx(kb, 3), 'big'); row('<span class="note">' + esc(Math.abs(d) < 0.05 ? t('exact') : t(d > 0 ? 'over' : 'under', Math.abs(d).toFixed(1))) + '</span>', '');
      if (B.k) { const df = (kb / B.k - 1) * 100; row(esc(t('kBown')), fx(B.k, 3), 'dim'); row(esc(t('diff')), '<span class="' + (Math.abs(df) > 2 ? 'bad' : 'good') + '">' + pct(df) + '</span>'); } }
    else if (B.k) row(esc(t('kBown')), fx(B.k, 3), 'dim');
  }
  $('nums').innerHTML = rows.join('');
}
function srcText(p) { return p.src === 'user' ? t('sUser') : (p.src === 'pred' ? t('sPred') : (p.kind === 0 ? t('sTex') : t('sRel'))); }
function points() {
  const lv = fitted(), res = {}; if (tied) lv.forEach(p => { res[p.id] = miss(TT, p) * 100; }); else if (FIT.all) lv.forEach((p, i) => { res[p.id] = FIT.all.res[i] * 100; });   // tied: the misfit is counted from the transform of the user's points
  const vals = (tied ? lv.filter(sure) : lv).map(p => res[p.id]).filter(r => r !== undefined).sort((a, b) => a - b), med = vals.length ? vals[Math.floor(vals.length / 2)] : 0, lim = Math.max(3 * med, 6);
  const red = p => res[p.id] > (tied && !sure(p) ? FAR * 100 : lim);   // tied: an untouched point is red when it stands further than FAR from its place
  let h = '<tr><th>' + esc(t('cN')) + '</th><th>' + esc(t('cSt')) + '</th><th>' + esc(t('cSrc')) + '</th><th class="r">' + esc(t('cRes')) + '</th></tr>';
  for (const p of S.pts) { const cls = p.st === 'del' ? 'st-del' : (p.st === 'ok' ? 'st-ok' : (p.src === 'pred' && !p.moved ? 'st-pred' : 'st-new')), r = res[p.id];
    h += '<tr data-id="' + p.id + '" class="' + cls + (p.id === sel ? ' sel' : '') + '"><td><span class="dot"></span>' + p.id + '</td><td>' + esc(t(p.st === 'ok' ? 'stOk' : (p.st === 'del' ? 'stDel' : 'stNew'))) + '</td><td>' + esc(srcText(p)) + (p.moved && p.src !== 'user' ? ', ' + esc(t('moved')) : '') + '</td><td class="r' + (r !== undefined && lv.length > 3 && red(p) ? ' bad' : '') + '">' + (r === undefined || lv.length < 3 ? '' : r.toFixed(1)) + '</td></tr>'; }
  if (!S.pts.length) h += '<tr><td colspan="4" class="note">' + esc(t('noPts')) + '</td></tr>';
  $('pts').innerHTML = h; const r = $('pts').querySelector('tr.sel'); if (r && r.scrollIntoView) r.scrollIntoView({block: 'nearest'});
}
function pairInfo() {
  const has = cur.pts && cur.pts.length; let s = cur.src === 'auto' || (!cur.src && cur.auto) ? t('pAuto', cur.auto ? cur.auto.n : cur.pts.length) : (cur.src === 'chain' ? t(has ? 'pChain' : 'pChain0') : t('pGeo'));
  if (!has && !fitted().length && cur.overlap !== undefined && cur.overlap !== null) s += ' ' + (cur.overlap > 0 ? t('gapOver', Math.round(cur.overlap * 100)) : t(cur.gap > 80 ? 'gapFar' : 'gapNear', Math.round(cur.gap)));
  let h = '<span' + (cur.src === 'auto' || (!cur.src && cur.auto) ? '' : ' class="warn"') + '>' + esc(s) + '</span>' + (tied ? '<div style="margin-top:6px"><span class="warn">' + esc(t('pTied', FAR)) + '</span></div>' + loneHtml() : '') + (free ? '<div style="margin-top:6px">' + esc(t('pFree')) + '</div>' : '');
  const parts = cur.auto && cur.parts ? cur.parts : [], rods = cur.auto && cur.rods ? cur.rods : null; let worst = 0;   // what the search found besides the scale: other parts of the site, the rods
  for (const q of parts) { const d = (q.scale / cur.auto.scale - 1) * 100; worst = Math.max(worst, Math.abs(d));
    h += '<br><span class="warn">' + esc(t('pPart', q.n, Math.abs(q.turn) >= 0.3 ? t('pPartTurn', fx(Math.abs(q.turn), 1)) : t('pPartShift', fx(q.apart, 1)), fx(q.scale, 4), Math.abs(d) < 0.1 ? t('pPartSame') : pct(d)) + (q.rods ? ' ' + t('pPartRods', q.rods) : '')) + '</span>'; }
  if (parts.length) h += '<br>' + esc(t(rods && rods.chosen ? 'pByRods' : 'pLargest')) + (worst >= 0.3 ? ' ' + esc(t('pPartK', worst.toFixed(1))) : '');
  if (rods && rods.all) h += '<br>' + esc(t('pRods', rods.near, rods.all, rods.r || 10) + (2 * rods.near < rods.all ? ' ' + t('pRodsFar') : ''));
  $('pairInfo').innerHTML = h;
}
function sidePanel() {
  numbers(); points(); const p = sel !== null ? pt(sel) : null; $('bOk').disabled = !p || p.st === 'del'; $('bDel').disabled = !p; $('bDel').textContent = p && p.st === 'del' ? t('bRestore') : t('bDel'); $('bUndo').disabled = !undo.length;
  $('pairStatus').value = S.status || ''; if (document.activeElement !== $('note')) $('note').value = S.note || '';
  const td = todoOf(cur), s = td && TD_NOTE[td[0]] ? todoText(td) : ''; $('todoNote').textContent = s ? s.charAt(0).toUpperCase() + s.slice(1) + '.' : '';
}
function texts() {
  const ttl = D.name ? t('titleOf', D.name) : (D.title || t('title'));
  document.documentElement.lang = lang; document.title = ttl; $('ttl').textContent = ttl; $('lbRelief').textContent = t('relief'); $('lbSeals').textContent = t('seals'); $('lbMarks').textContent = t('marks'); $('lbFree').textContent = t('free'); $('btnSave').textContent = t('save'); $('btnLoad').textContent = t('load'); $('btnLang').textContent = t('lang');
  $('hScale').textContent = t('hScale'); $('hPts').textContent = t('hPts'); $('bOk').textContent = t('bOk'); $('bNew').textContent = t('bNew'); $('bUndo').textContent = t('bUndo'); $('hStatus').textContent = t('hStatus'); $('bReset').textContent = t('bReset'); $('note').placeholder = t('notePh'); $('autosave').textContent = t(SAVE_URL ? 'autosaveUrl' : 'autosave');
  $('pairStatus').innerHTML = [['', 'ps'], ['done', 'psDone'], ['none', 'psNone'], ['skip', 'psSkip']].map(o => '<option value="' + o[0] + '">' + esc(t(o[1])) + '</option>').join('');
  $('lbSealsWrap').style.display = Object.keys(N).some(k => N[k].sealpts) ? '' : 'none';
  $('helpBox').innerHTML = '<h2>' + esc(t('helpTitle')) + '</h2><p>' + t('helpIntro') + '</p><table>' + TXT[lang].help.filter(r => PAIRS.length > 1 || (r[0].indexOf('PageDown') < 0 && r[0] !== 'U')).map(r => '<tr><td>' + esc(r[0]) + '</td><td>' + esc(r[1]) + '</td></tr>').join('') + '</table><p>' + esc(t('helpEnd')) + '</p><p><button id="helpClose">' + esc(t('close')) + '</button></p>';
  $('helpClose').onclick = () => $('help').classList.remove('on');
}
function all() { caps(); pairInfo(); fillPairs(); sidePanel(); redraw(); }
function showTodo() {
  /* the pairs that are not finished, each with what it still needs; a click on a row opens the pair */
  if (PAIRS.length < 2) return; const L = PAIRS.map(p => [p, todoOf(p)]).filter(x => x[1]); let h = '<h2>' + esc(t('todoTitle', L.length, PAIRS.length)) + '</h2>';
  if (L.length) h += '<p class="note">' + esc(t('todoIntro')) + '</p><table>' + L.map(x => '<tr data-id="' + esc(x[0].id) + '" tabindex="0"' + (x[0] === cur ? ' class="sel"' : '') + '><td>' + esc(x[0].haulout || '') + '</td><td>' + esc(nodeShort(N[x[0].a], x[0].a) + ' → ' + nodeShort(N[x[0].b], x[0].b)) + '</td><td>' + esc(todoText(x[1])) + '</td></tr>').join('') + '</table>';
  else h += '<p>' + esc(t('todoNone')) + '</p>';
  $('todoBox').innerHTML = h + '<p><button id="todoClose">' + esc(t('close')) + '</button></p>'; $('todoClose').onclick = hideTodo; $('todo').classList.add('on');
  ($('todoBox').querySelector('tr.sel') || $('todoBox').querySelector('tr[data-id]') || $('todoClose')).focus();
}
function hideTodo() { const f = document.activeElement; if (f && f.blur && $('todo').contains(f)) f.blur(); $('todo').classList.remove('on'); }
function pickTodo(e) { const r = e.target && e.target.closest ? e.target.closest('tr[data-id]') : null; if (!r) return false; const p = PAIRS.find(q => q.id === r.dataset.id); hideTodo(); if (p) openPair(p); return true; }
let toastT = 0; function toast(s) { const e = $('toast'); e.textContent = s; e.style.display = 'block'; clearTimeout(toastT); toastT = setTimeout(() => { e.style.display = 'none'; }, 3800); }

/* ------------------------------------------------------------------ actions */
function snap() { undo.push(JSON.stringify({pts: S.pts, status: S.status, sel: sel, pend: pending})); if (undo.length > 200) undo.shift(); }
function changed(keepView) { const was = tied; refit(); store(); if (!keepView && sel !== null) centreOn(sel); pairInfo(); fillPairs(); sidePanel(); redraw(); if (tied && !was) toast(t('tiedOn')); }
function dropPending() { if (!pending) return; const p = pt(pending.id); pending = null; if (p) { p.st = 'del'; refit(); store(); } }   // a point left with one half only is removed
function endPending() {
  /* the second half of a new point is put: the point counts from now on; windows that the page had set apart itself move together again */
  const was = autoFree; pending = null; if (was) { free = false; autoFree = false; V.f = 1; $('cbFree').checked = false; }
  changed(); if (was) toast(t('linked'));
}
function select(id, noCentre) { if (pending && pending.id !== id) dropPending(); sel = id; if (id !== null && !noCentre) centreOn(id); sidePanel(); redraw(); }
function nextNew(from) { const n = S.pts.length; if (!n) return null; let i = S.pts.findIndex(p => p.id === from); for (let k = 1; k <= n; k++) { const p = S.pts[(i + k + n) % n]; if (p.st === 'new') return p.id; } return null; }
function step(d) { const n = S.pts.length; if (!n) return; let i = S.pts.findIndex(p => p.id === sel); i = i < 0 ? (d > 0 ? 0 : n - 1) : (i + d + n) % n; select(S.pts[i].id); }
function accept() {
  const p = sel !== null ? pt(sel) : null; if (!p || p.st === 'del') return; if (pending && pending.id === p.id) { toast(t('putOther')); return; } snap(); p.st = 'ok'; const nx = nextNew(p.id);
  if (nx === null) { if (!S.status && S.pts.filter(q => q.st === 'ok').length >= 3) S.status = 'done'; toast(t(PAIRS.length === 1 ? 'allOkOne' : 'allOk')); } else sel = nx;
  changed();
}
function removeOrRestore() { const p = sel !== null ? pt(sel) : null; if (!p) return; snap(); if (pending && pending.id === p.id) pending = null; if (p.st === 'del') { p.st = 'new'; changed(); return; } p.st = 'del'; const nx = nextNew(p.id); if (nx !== null) sel = nx; else if (!S.status && S.pts.filter(q => q.st === 'ok').length >= 3) { S.status = 'done'; toast(t(PAIRS.length === 1 ? 'allOkOne' : 'allOk')); } changed(); }
function addPoint(a, b) {
  const A = N[cur.a], B = N[cur.b]; dropPending(); if (!inside(a, A) || !inside(b, B)) toast(t('outside')); snap();
  const id = S.pts.reduce((m, p) => Math.max(m, p.id), 0) + 1; S.pts.push({id: id, a: clampTo(a, A), b: clampTo(b, B), st: 'new', src: 'user', kind: -1, moved: false}); if (S.status === 'done') S.status = ''; sel = id; changed();
}
function addHalf(side, q) {
  /* the windows move separately: the point is put in this window; its other half waits in the centre of the other window for the second Ctrl+click */
  const o = side === 'A' ? 'B' : 'A', c = clampTo((o === 'A' ? V.A : V.B).slice(), nodeOf(o)), m = clampTo(q, nodeOf(side)); snap();
  const id = S.pts.reduce((k, p) => Math.max(k, p.id), 0) + 1; S.pts.push({id: id, a: side === 'A' ? m : c, b: side === 'A' ? c : m, st: 'new', src: 'user', kind: -1, moved: false});
  if (S.status === 'done') S.status = ''; sel = id; pending = {id: id, side: o}; changed(true); toast(t('putOther'));
}
function movePoint(p, sideKey, pos) { p[sideKey === 'A' ? 'a' : 'b'] = clampTo(pos, nodeOf(sideKey)); p.moved = true; }
function doUndo() {
  if (!undo.length) return; const u = JSON.parse(undo.pop()); S.pts = u.pts; S.status = u.status; sel = pt(u.sel) ? u.sel : null; pending = u.pend && u.pend.id === sel ? u.pend : null;
  if (pending && !free && !fitted().length && !trusted()) { free = true; autoFree = true; $('cbFree').checked = true; }
  changed();
}
function openPair(p, keepSel) {
  dropPending(); cur = p; S = ST[cur.id]; undo = []; backView = null; ghost = null; refit();
  free = autoFree = !fitted().length && !trusted(); V.f = 1; $('cbFree').checked = free;   // no points and no automatic placing: the windows cannot follow each other, so they move separately
  if (!keepSel || !pt(sel)) { const f = S.pts.find(q => q.st === 'new') || S.pts.find(q => q.st !== 'del') || null; sel = f ? f.id : null; }
  if (sel !== null) { centreOn(sel); if (V.z < 0.6) V.z = 2.5; } else wholeImage();
  storeUi(); all();
}
function stepPair(d) { const i = PAIRS.indexOf(cur) + d; if (i >= 0 && i < PAIRS.length) openPair(PAIRS[i]); }
function resultOf(p) {
  const s = ST[p.id], A = N[p.a], B = N[p.b], ok = s.pts.filter(q => q.st === 'ok'), f = fitSim(ok.map(q => [q.a[0] * A.res, q.a[1] * A.res]), ok.map(q => [q.b[0] * B.res, q.b[1] * B.res])), r = {};
  if (f) ok.forEach((q, i) => { r[q.id] = f.res[i]; });
  return {id: p.id, haulout: p.haulout || null, a: p.a, b: p.b, group: p.group || null, status: s.status || '', note: s.note || '', res_a: A.res, res_b: B.res, k_a: A.k || null, k_b_rods: B.k || null, auto_scale: p.auto ? p.auto.scale : null, auto_n: p.auto ? p.auto.n : 0,
    n_checked: ok.length, scale: f ? +f.scale.toFixed(6) : null, scale_se: f && f.se !== null ? +f.se.toFixed(6) : null, rms_cm: f ? +(f.rms * 100).toFixed(2) : null, turn_deg: f ? +(f.rot * 180 / Math.PI).toFixed(3) : null, k_b: f && A.k ? +(A.k * f.scale).toFixed(5) : null,
    pts: s.pts.map(q => ({id: q.id, a: [+q.a[0].toFixed(2), +q.a[1].toFixed(2)], b: [+q.b[0].toFixed(2), +q.b[1].toFixed(2)], st: q.st, src: q.src, kind: q.kind, moved: !!q.moved, misfit_cm: r[q.id] === undefined ? null : +(r[q.id] * 100).toFixed(2)}))};
}
function download(name, text) { const a = document.createElement('a'), u = URL.createObjectURL(new Blob([text], {type: 'application/json'})); a.href = u; a.download = name; document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(u), 4000); }
function save() {
  store(); const d = new Date(), p2 = n => String(n).padStart(2, '0'), stamp = d.getFullYear() + p2(d.getMonth() + 1) + p2(d.getDate()) + '_' + p2(d.getHours()) + p2(d.getMinutes()), name = 'scale_points_result_' + stamp + '.json';
  const text = JSON.stringify({app: 'scale-points', version: D.version || null, saved: d.toISOString(), unit: 'pixels of each image, from its top left corner', pairs: PAIRS.map(resultOf)}, null, 1);
  if (SAVE_URL) { fetch(SAVE_URL, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: text}).then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); toast(t('sent')); }).catch(e => { download(name, text); toast(t('notSent', e.message)); }); }
  else { download(name, text); toast(t('saved', name)); }
}
function load(file) {
  const rd = new FileReader(); rd.onload = () => { let n = 0; try { const j = JSON.parse(rd.result); if (!j || !Array.isArray(j.pairs)) throw new Error('x');
      for (const q of j.pairs) { const s = {pts: (q.pts || []).map(x => ({id: x.id, a: x.a, b: x.b, st: x.st === 'ok' || x.st === 'del' ? x.st : 'new', src: x.src || 'auto', kind: x.kind, moved: !!x.moved})), status: q.status || '', note: q.note || ''}; if (ST[q.id] && okState(s)) { ST[q.id] = s; try { localStorage.setItem(KEY + q.id, JSON.stringify(s)); } catch (e) { /* storage closed */ } n++; } }
    } catch (e) { toast(t('badFile')); return; } openPair(cur); toast(t('loaded', n)); };
  rd.readAsText(file);
}

/* ------------------------------------------------------------------ mouse */
function hit(P, x, y) {
  if (!showMarks) return null; const v = viewOf(P.side), key = P.side === 'A' ? 'a' : 'b'; let best = null, bd = 13;
  for (const p of S.pts) { const s = toScreen(v, P, p[key]), d = Math.hypot(s[0] - x, s[1] - y) - (p.id === sel ? 4 : 0); if (d < bd) { bd = d; best = {p: p, s: s}; } }
  return best;
}
function inMini(P, x, y) { const m = P.mini; return m && x >= m.x0 && y >= m.y0 && x <= m.x0 + m.w && y <= m.y0 + m.h; }
function goMini(P, x, y, only) { const m = P.mini, p = [(x - m.x0) / m.k, (y - m.y0) / m.k]; if (P.side === 'A') { V.A = p; if (!only) V.B = a2b(p); } else { V.B = p; if (!only) V.A = b2a(p); } redraw(); }
function setAct(s) { if (act !== s) { act = s; PN.A.pane.classList.toggle('act', s === 'A'); PN.B.pane.classList.toggle('act', s === 'B'); if (blink) redraw(); } }
function bind(P) {
  const cv = P.cv, xy = e => { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  cv.addEventListener('contextmenu', e => e.preventDefault());
  cv.addEventListener('pointerdown', e => {
    const m = xy(e), x = m[0], y = m[1]; setAct(P.side); if (document.activeElement && document.activeElement.blur && document.activeElement !== document.body) document.activeElement.blur();
    if (blink) return;
    if (e.button === 2) { const p = sel !== null ? pt(sel) : null; if (p && !inMini(P, x, y)) { const fin = pending && pending.id === p.id && pending.side === P.side; snap(); movePoint(p, P.side, toImage(viewOf(P.side), P, [x, y])); if (p.st === 'del') p.st = 'new'; if (fin) endPending(); else changed(); } return; }
    if (e.button !== 0 && e.button !== 1) return; e.preventDefault(); cv.setPointerCapture(e.pointerId);
    if (e.button === 0 && inMini(P, x, y)) { drag = {type: 'mini', P: P, only: free !== e.shiftKey}; goMini(P, x, y, drag.only); return; }
    if (e.button === 0 && (e.ctrlKey || e.metaKey)) { drag = {type: 'add', P: P, start: m, far: false}; return; }
    const h = e.button === 0 ? hit(P, x, y) : null;
    if (h) { drag = {type: 'mark', P: P, id: h.p.id, off: [h.s[0] - x, h.s[1] - y], start: m, far: false}; if (sel !== h.p.id) select(h.p.id, true); cv.style.cursor = 'grabbing'; return; }
    drag = {type: 'pan', P: P, last: m, only: e.shiftKey}; cv.style.cursor = 'move';
  });
  cv.addEventListener('pointermove', e => {
    const m = xy(e), x = m[0], y = m[1];
    if (!drag) { setAct(P.side); ghost = {side: P.side, ox: x - P.w / 2, oy: y - P.h / 2}; cv.style.cursor = inMini(P, x, y) ? 'pointer' : (hit(P, x, y) ? 'grab' : 'crosshair'); redraw(); return; }
    if (drag.P !== P) return;
    if (drag.type === 'pan') { panBy(P.side, x - drag.last[0], y - drag.last[1], free !== (drag.only || e.shiftKey)); drag.last = m; redraw(); }
    else if (drag.type === 'mini') goMini(P, x, y, drag.only);
    else if (drag.type === 'add') { if (Math.hypot(x - drag.start[0], y - drag.start[1]) > 4) drag.far = true; }
    else if (drag.type === 'mark') { if (!drag.far && Math.hypot(x - drag.start[0], y - drag.start[1]) < 3) return; const p = pt(drag.id); if (!p) return; if (!drag.far) { drag.far = true; snap(); } movePoint(p, P.side, toImage(viewOf(P.side), P, [x + drag.off[0], y + drag.off[1]])); redraw(); }
  });
  const up = e => {
    if (!drag || drag.P !== P) return; const d = drag, m = xy(e); drag = null; cv.style.cursor = 'crosshair'; try { cv.releasePointerCapture(e.pointerId); } catch (err) { /* already released */ }
    if (d.type === 'mark') { const p = pt(d.id); if (d.far && p) { if (p.st === 'del') p.st = 'new'; if (pending && pending.id === p.id && pending.side === P.side) endPending(); else changed(); } else select(d.id); }
    else if (d.type === 'add' && !d.far) {
      const q = toImage(viewOf(P.side), P, m), w = pending ? pt(pending.id) : null;
      if (w) { const fin = pending.side === P.side; snap(); movePoint(w, P.side, q); if (fin) endPending(); else { changed(true); toast(t('putOther')); } }   // the second half of a new point (or its first half put again)
      else if (free) addHalf(P.side, q);
      else if (P.side === 'A') addPoint(q, a2b(q)); else addPoint(b2a(q), q);
    }
    else if (d.type === 'pan') redraw();
  };
  cv.addEventListener('pointerup', up); cv.addEventListener('pointercancel', up);
  cv.addEventListener('pointerleave', () => { if (!drag) { ghost = null; redraw(); } });
  cv.addEventListener('wheel', e => { e.preventDefault(); const m = xy(e); zoomAt(P, m[0], m[1], Math.pow(1.0018, -e.deltaY * (e.deltaMode === 1 ? 33 : 1))); redraw(); }, {passive: false});
}

/* ------------------------------------------------------------------ keys (by position on the keyboard: any layout works) */
function nudge(dx, dy) {
  const p = sel !== null ? pt(sel) : null; if (!p || blink) return; const now = Date.now(); if (now - nudgeT > 900) snap(); nudgeT = now;
  const v = viewOf(act), m = act === 'A' ? p.a : p.b; movePoint(p, act, [m[0] + (v.cos * dx + v.sin * dy) / v.z, m[1] + (-v.sin * dx + v.cos * dy) / v.z]); if (p.st === 'del') p.st = 'new'; changed();
}
window.addEventListener('keydown', e => {
  const tg = e.target, typing = tg && (tg.tagName === 'TEXTAREA' || tg.tagName === 'SELECT' || (tg.tagName === 'INPUT' && tg.type !== 'checkbox'));
  if ($('help').classList.contains('on')) { if (e.code === 'Escape' || e.code === 'Enter' || e.code === 'Space') { $('help').classList.remove('on'); e.preventDefault(); } return; }
  if ($('todo').classList.contains('on')) {
    if (e.code === 'Escape' || e.code === 'KeyU') hideTodo();
    else if (e.code === 'ArrowDown' || e.code === 'ArrowUp') { const rows = Array.from($('todoBox').querySelectorAll('tr[data-id]')), nx = rows[rows.indexOf(document.activeElement) + (e.code === 'ArrowDown' ? 1 : -1)]; if (nx) nx.focus(); }
    else if ((e.code === 'Enter' || e.code === 'NumpadEnter' || e.code === 'Space') && pickTodo(e)) { /* the pair of the row is opened */ }
    else return;
    e.preventDefault(); return;
  }
  if (typing) { if (e.code === 'Escape') tg.blur(); return; }
  if ((e.ctrlKey || e.metaKey) && e.code === 'KeyZ') { e.preventDefault(); doUndo(); return; }
  if ((e.ctrlKey || e.metaKey) && e.code === 'KeyS') { e.preventDefault(); save(); return; }
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const st = e.shiftKey ? 5 : 1; let used = true;
  switch (e.code) {
    case 'Enter': case 'NumpadEnter': accept(); break;
    case 'Delete': case 'Backspace': removeOrRestore(); break;
    case 'Space': if (!blink) { blink = true; redraw(); } break;
    case 'ArrowLeft': nudge(-st, 0); break; case 'ArrowRight': nudge(st, 0); break; case 'ArrowUp': nudge(0, -st); break; case 'ArrowDown': nudge(0, st); break;
    case 'Tab': case 'BracketRight': step(e.shiftKey && e.code === 'Tab' ? -1 : 1); break; case 'BracketLeft': step(-1); break;
    case 'KeyN': addPoint(V.A.slice(), V.B.slice()); break;
    case 'KeyR': $('cbRelief').checked = !$('cbRelief').checked; layer = $('cbRelief').checked ? 'r' : 'o'; redraw(); break;
    case 'KeyH': $('cbMarks').checked = !$('cbMarks').checked; showMarks = $('cbMarks').checked; redraw(); break;
    case 'KeyL': setFree(!free, false); break;
    case 'KeyC': if (sel !== null) { centreOn(sel); if (backView) { V.z = backView; backView = null; } redraw(); } break;
    case 'KeyF': backView = backView || V.z; wholeImage(); redraw(); break;
    case 'Equal': case 'NumpadAdd': zoomAt(PN[act], PN[act].w / 2, PN[act].h / 2, 1.3); redraw(); break; case 'Minus': case 'NumpadSubtract': zoomAt(PN[act], PN[act].w / 2, PN[act].h / 2, 1 / 1.3); redraw(); break;
    case 'PageDown': stepPair(1); break; case 'PageUp': stepPair(-1); break;
    case 'KeyU': if (PAIRS.length > 1) showTodo(); else used = false; break;
    case 'F1': $('help').classList.add('on'); break;
    case 'Slash': if (e.shiftKey) $('help').classList.add('on'); else used = false; break;
    default: used = false;
  }
  if (used) e.preventDefault();
});
window.addEventListener('keyup', e => { if (e.code === 'Space' && blink) { blink = false; redraw(); } });
window.addEventListener('blur', () => { if (blink) { blink = false; redraw(); } });

/* ------------------------------------------------------------------ controls */
const click = (id, f) => $(id).addEventListener('click', e => { f(e); e.currentTarget.blur(); });
click('bOk', accept); click('bDel', removeOrRestore); click('bNew', () => addPoint(V.A.slice(), V.B.slice())); click('bUndo', doUndo); click('btnSave', save); click('prevPair', () => stepPair(-1)); click('nextPair', () => stepPair(1));
click('bReset', () => { if (window.confirm(t('askReset'))) { ST[cur.id] = fresh(cur); sel = null; openPair(cur); store(); } });
click('btnLoad', () => $('fileLoad').click()); $('fileLoad').addEventListener('change', e => { if (e.target.files[0]) load(e.target.files[0]); e.target.value = ''; });
click('btnLang', () => { lang = lang === 'ru' ? 'en' : 'ru'; storeUi(); texts(); all(); }); click('btnHelp', () => $('help').classList.add('on'));
$('help').addEventListener('click', e => { if (e.target === $('help')) $('help').classList.remove('on'); });
click('btnTodo', showTodo); $('todo').addEventListener('click', e => { if (e.target === $('todo')) hideTodo(); else pickTodo(e); });
$('pairSel').addEventListener('change', e => { const p = PAIRS.find(q => q.id === e.target.value); e.target.blur(); if (p) openPair(p); });
$('cbRelief').addEventListener('change', e => { layer = e.target.checked ? 'r' : 'o'; e.target.blur(); redraw(); });
$('cbMarks').addEventListener('change', e => { showMarks = e.target.checked; e.target.blur(); redraw(); });
$('cbSeals').addEventListener('change', e => { showSeals = e.target.checked; e.target.blur(); redraw(); });
$('cbFree').addEventListener('change', e => { setFree(e.target.checked, false); e.target.blur(); });
$('pairStatus').addEventListener('change', e => { snap(); S.status = e.target.value; e.target.blur(); store(); fillPairs(); sidePanel(); });
$('note').addEventListener('input', e => { S.note = e.target.value; store(); });
$('pairInfo').addEventListener('click', e => { if (e.target.id === 'bBack') putBack(); });
$('pts').addEventListener('click', e => { const r = e.target.closest('tr[data-id]'); if (r) select(+r.dataset.id); });
bind(PN.A); bind(PN.B); window.addEventListener('resize', resize); if (window.ResizeObserver) new ResizeObserver(resize).observe($('cvA').parentElement);
if (PAIRS.length === 1) for (const id of ['prevPair', 'pairSel', 'nextPair', 'progress']) $(id).style.display = 'none';      // one pair: nothing to choose
texts(); resize(); openPair(cur);
if (!ui.cur && D.help !== false) $('help').classList.add('on');        // first opening: how to work (the plugin turns it off after the first checks)
})();
