/*
 * 單行即時翻譯斷句與快切節奏測試
 * 執行：node dev_tests/test_caption_pacer.js
 */
const assert = require('assert');
const { CaptionPacer, splitIntoChunks, cleanCaptionText } = require('../ui/js/caption_pacer.js');

const measurePx = (s) => {
  let w = 0;
  for (let i = 0; i < s.length; i++) {
    w += s.charCodeAt(i) > 0xff ? 16.5 : 9.2;
  }
  return w;
};

// 1. 短句不分段
{
  const chunks = splitIntoChunks('大家好，歡迎來到今天的直播！', 400, measurePx);
  assert.deepStrictEqual(chunks, ['大家好，歡迎來到今天的直播！']);
  console.log('PASS short text stays single chunk');
}

// 2. 帶標點長句應於自然標點切分且每段 <= maxPx
{
  const maxPx = 300;
  const text = '今天我們要介紹一個新功能，它可以把即時翻譯直接放進膠囊裡面，而且完全不改變原本的大小。';
  const chunks = splitIntoChunks(text, maxPx, measurePx);
  assert(chunks.length >= 3, `expected >= 3 chunks, got ${chunks.length}`);
  for (const c of chunks) {
    assert(measurePx(c) <= maxPx + 1e-6, `chunk exceeds maxPx: ${c} (${measurePx(c)})`);
  }
  assert(/[，。]$/.test(chunks[0]), `expected punctuation split at end of first chunk: ${chunks[0]}`);
  console.log('PASS punctuated long Chinese splits at natural clause boundaries');
}

// 3. 無標點長句硬切保護（不超出 maxPx）
{
  const maxPx = 180;
  const text = '這是一段完全沒有任何標點符號而且混雜著EnglishWords測試單行寬度硬切邏輯的超長字串';
  const chunks = splitIntoChunks(text, maxPx, measurePx);
  assert(chunks.length >= 3, 'unpunctuated text should split into multiple chunks');
  for (const c of chunks) {
    assert(measurePx(c) <= maxPx + 1e-6, `hard-cut chunk exceeded maxPx: ${c}`);
  }
  console.log('PASS unpunctuated mixed text hard-cuts strictly within maxPx');
}

// 4. 串流逐字增長：單行內不閃爍 (isNewChunk === false)，溢出後於 minDwellMs 後快切
{
  const events = [];
  const pacer = new CaptionPacer({
    getMaxWidth: () => 200,
    measureFn: measurePx,
    minDwellMs: 750,
    maxDwellMs: 2100,
    fastDwellMs: 600,
    onDisplay: (text, isNewChunk) => events.push({ text, isNewChunk })
  });

  pacer.pushCaption('大家好', 1000);
  pacer.pushCaption('大家好今天', 1150);
  pacer.pushCaption('大家好今天我們要來看', 1300);
  assert.strictEqual(events[0].isNewChunk, true);
  assert.strictEqual(events[1].isNewChunk, false);
  assert.strictEqual(events[2].isNewChunk, false);

  // 擴展到第二段，尚未達 dwell 時間不會提前切
  pacer.pushCaption('大家好今天我們要來看一場非常精彩的直播內容！', 1400);
  const beforeTickCount = events.length;
  pacer.tick(1500);
  assert.strictEqual(events.length, beforeTickCount, 'should hold chunk until dwell elapsed');

  // 經過足夠時間後 tick 觸發切段
  pacer.tick(3600);
  assert.strictEqual(events.length, beforeTickCount + 1);
  assert.strictEqual(events.at(-1).isNewChunk, true);
  assert(events.at(-1).text.includes('直播內容'), `expected second chunk, got ${events.at(-1).text}`);
  console.log('PASS streaming growth updates in-place and cuts cleanly after dwell');
}

// 5. 長句積壓 (3~5 段) 加速停留並快跳落後片段
{
  const events = [];
  const pacer = new CaptionPacer({
    getMaxWidth: () => 180,
    measureFn: measurePx,
    minDwellMs: 750,
    maxDwellMs: 2100,
    fastDwellMs: 600,
    onDisplay: (text, isNewChunk) => events.push({ text, isNewChunk })
  });

  const longBurst = '第一段話講得很快，第二段話緊接著出現，第三段話繼續累積，第四段話也已經來了，第五段話是最新內容。';
  const chunks = splitIntoChunks(longBurst, 180, measurePx);
  assert(chunks.length >= 4, `expected >= 4 chunks for burst test, got ${chunks.length}`);

  pacer.pushCaption(longBurst, 1000);
  assert(pacer.chunks.length <= 4, 'brand-new giant sentence should cap at <= 4 chunks');
  const dwell = pacer.calcDwellMs(pacer.chunks[0], pacer.chunks.length - 1);
  assert(dwell <= 1200, `expected accelerated dwell <= 1200ms, got ${dwell}`);

  pacer.tick(1000 + dwell + 10);
  assert.strictEqual(events.length, 2);
  // backlog >= 3 時應跳到 chunks.length - 2，避免落後太多
  assert.strictEqual(events[1].text, chunks[chunks.length - 2]);
  console.log('PASS burst backlog accelerates dwell and skips stale middle chunks');
}

// 6. 新句子立刻中斷舊句殘留片段
{
  const events = [];
  const pacer = new CaptionPacer({
    getMaxWidth: () => 180,
    measureFn: measurePx,
    onDisplay: (text, isNewChunk) => events.push({ text, isNewChunk })
  });

  pacer.pushCaption('這是上一句非常非常長而且還沒播完的舊字幕內容。', 1000);
  pacer.pushCaption('完全不同的新句子。', 1200);
  assert.strictEqual(events.at(-1).text, '完全不同的新句子。');
  assert.strictEqual(events.at(-1).isNewChunk, true);
  // 舊句不該再由 tick 冒出
  pacer.tick(5000);
  assert.strictEqual(events.at(-1).text, '完全不同的新句子。');
  console.log('PASS new sentence immediately preempts previous sentence backlog');
}

console.log('ALL PASS');
