/**
 * ============================================================================
 * Smart Single-Line Caption Pacer for 44px Liquid Capsule
 * ============================================================================
 * Splits long streaming translated captions along natural punctuation clauses
 * within the current capsule pixel budget and accelerates switch timing when
 * speech outpaces a single line.
 */
(function (root) {
  'use strict';

  const DEFAULT_FONT = "700 16px 'Segoe UI Variable Text', 'Microsoft JhengHei UI', 'PingFang TC', sans-serif";
  let cachedMeasureCtx = null;

  function cleanCaptionText(raw) {
    if (raw === null || raw === undefined) return '';
    return String(raw)
      .replace(/[\u200b-\u200f\ufeff]/g, '')
      .replace(/[\r\n\t]+/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function fallbackMeasurePx(str) {
    let w = 0;
    for (let i = 0; i < str.length; i++) {
      w += str.charCodeAt(i) > 0xff ? 16.5 : 9.2;
    }
    return w;
  }

  function defaultMeasureTextPx(str) {
    if (!str) return 0;
    if (typeof document !== 'undefined' && typeof document.createElement === 'function') {
      if (!cachedMeasureCtx) {
        try {
          const canvas = document.createElement('canvas');
          const ctx = canvas && typeof canvas.getContext === 'function' ? canvas.getContext('2d') : null;
          if (ctx) {
            ctx.font = DEFAULT_FONT;
            cachedMeasureCtx = ctx;
          }
        } catch (e) {
          cachedMeasureCtx = null;
        }
      }
      if (cachedMeasureCtx && typeof cachedMeasureCtx.measureText === 'function') {
        return cachedMeasureCtx.measureText(str).width;
      }
    }
    return fallbackMeasurePx(str);
  }

  const TIER1_BREAK = /[。！？!?…]/;
  const TIER2_BREAK = /[，、；：,;:]/;
  const TIER3_BREAK = /[\s」』》）】\)"'”]/;

  function findPreferredBreak(str, fitLen) {
    const minIdx = Math.max(0, Math.floor(fitLen * 0.45));
    const tiers = [TIER1_BREAK, TIER2_BREAK, TIER3_BREAK];
    for (let t = 0; t < tiers.length; t++) {
      const re = tiers[t];
      for (let i = fitLen - 1; i >= minIdx; i--) {
        if (re.test(str.charAt(i))) {
          return i + 1;
        }
      }
    }
    return fitLen;
  }

  function findMaxFitLen(str, maxPx, measureFn) {
    let lo = 1;
    let hi = str.length;
    let best = 1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (measureFn(str.slice(0, mid)) <= maxPx) {
        best = mid;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    return best;
  }

  function splitIntoChunks(text, maxPx, measureFn) {
    const cleaned = cleanCaptionText(text);
    if (!cleaned) return [];
    const measure = typeof measureFn === 'function' ? measureFn : defaultMeasureTextPx;
    const budget = Math.max(80, Number(maxPx) || 560);

    if (measure(cleaned) <= budget) {
      return [cleaned];
    }

    const chunks = [];
    let rest = cleaned;
    while (rest.length > 0) {
      if (measure(rest) <= budget) {
        chunks.push(rest);
        break;
      }
      const fitLen = findMaxFitLen(rest, budget, measure);
      let cutLen = rest.length > fitLen ? findPreferredBreak(rest, fitLen) : fitLen;
      if (cutLen < 1) cutLen = 1;

      const piece = rest.slice(0, cutLen).trim();
      if (piece) chunks.push(piece);
      rest = rest.slice(cutLen).trimStart();
    }
    return chunks;
  }

  function clamp(minVal, maxVal, value) {
    return Math.max(minVal, Math.min(maxVal, value));
  }

  function calcWeightedLength(str) {
    let weight = 0;
    for (let i = 0; i < str.length; i++) {
      weight += str.charCodeAt(i) > 0xff ? 1.0 : 0.5;
    }
    return weight;
  }

  function longestCommonPrefixLen(a, b) {
    const len = Math.min(a.length, b.length);
    let i = 0;
    while (i < len && a.charCodeAt(i) === b.charCodeAt(i)) {
      i++;
    }
    return i;
  }

  class CaptionPacer {
    constructor(options) {
      const opts = options || {};
      this.getMaxWidth = typeof opts.getMaxWidth === 'function' ? opts.getMaxWidth : () => 560;
      this.measureFn = typeof opts.measureFn === 'function' ? opts.measureFn : defaultMeasureTextPx;
      this.onDisplay = typeof opts.onDisplay === 'function' ? opts.onDisplay : () => {};
      this.minDwellMs = Number.isFinite(opts.minDwellMs) ? opts.minDwellMs : 750;
      this.maxDwellMs = Number.isFinite(opts.maxDwellMs) ? opts.maxDwellMs : 2100;
      this.fastDwellMs = Number.isFinite(opts.fastDwellMs) ? opts.fastDwellMs : 600;
      this.reset();
    }

    reset() {
      this.chunks = [];
      this.lastRawText = '';
      this.lastShownChunk = '';
      this.currentIndex = -1;
      this.currentShownAt = 0;
      this.nextSwitchAt = 0;
    }

    calcDwellMs(chunk, backlogCount) {
      const weighted = calcWeightedLength(chunk || '');
      const base = clamp(this.minDwellMs, this.maxDwellMs, 500 + weighted * 85);
      if (backlogCount >= 3) {
        return clamp(500, 950, base * 0.48);
      }
      if (backlogCount >= 2) {
        return clamp(this.fastDwellMs, 1200, base * 0.60);
      }
      return base;
    }

    isContinuation(prev, next) {
      if (!prev || !next) return false;
      const minLen = Math.min(prev.length, next.length);
      const threshold = Math.min(6, Math.max(2, Math.floor(minLen * 0.5)));
      return longestCommonPrefixLen(prev, next) >= threshold;
    }

    _emit(text, isNewChunk) {
      this.lastShownChunk = text;
      this.onDisplay(text, !!isNewChunk);
    }

    pushCaption(rawText, nowMs) {
      const cleaned = cleanCaptionText(rawText);
      if (!cleaned || cleaned === this.lastRawText) return;
      const now = Number.isFinite(nowMs) ? nowMs : Date.now();
      const maxWidth = Math.max(180, Number(this.getMaxWidth()) || 560);
      let chunks = splitIntoChunks(cleaned, maxWidth, this.measureFn);
      if (!chunks.length) return;

      if (this.currentIndex >= 0 && this.isContinuation(this.lastRawText, cleaned)) {
        this.chunks = chunks;
        this.lastRawText = cleaned;
        this.currentIndex = Math.min(this.currentIndex, chunks.length - 1);
        const backlog = chunks.length - 1 - this.currentIndex;

        if (backlog === 0) {
          if (chunks[this.currentIndex] !== this.lastShownChunk) {
            this._emit(chunks[this.currentIndex], false);
          }
          this.nextSwitchAt = 0;
          return;
        }

        if (chunks[this.currentIndex] !== this.lastShownChunk) {
          this._emit(chunks[this.currentIndex], false);
        }

        const dwell = this.calcDwellMs(chunks[this.currentIndex], backlog);
        const elapsed = now - this.currentShownAt;
        if (elapsed >= dwell || (backlog >= 3 && elapsed >= this.fastDwellMs)) {
          this.currentIndex = backlog >= 3 ? chunks.length - 2 : this.currentIndex + 1;
          this.currentShownAt = now;
          this._emit(chunks[this.currentIndex], true);
          const rem = chunks.length - 1 - this.currentIndex;
          this.nextSwitchAt = rem > 0 ? now + this.calcDwellMs(chunks[this.currentIndex], rem) : 0;
        } else {
          this.nextSwitchAt = this.currentShownAt + dwell;
        }
        return;
      }

      if (chunks.length > 4) {
        chunks = chunks.slice(-4);
      }
      this.chunks = chunks;
      this.lastRawText = cleaned;
      this.currentIndex = 0;
      this.currentShownAt = now;
      this._emit(chunks[0], true);
      this.nextSwitchAt = chunks.length > 1 ? now + this.calcDwellMs(chunks[0], chunks.length - 1) : 0;
    }

    tick(nowMs) {
      const now = Number.isFinite(nowMs) ? nowMs : Date.now();
      if (this.nextSwitchAt > 0 && now >= this.nextSwitchAt && this.currentIndex + 1 < this.chunks.length) {
        const remaining = this.chunks.length - 1 - this.currentIndex;
        this.currentIndex = remaining >= 3 ? this.chunks.length - 2 : this.currentIndex + 1;
        this.currentShownAt = now;
        this._emit(this.chunks[this.currentIndex], true);
        const newBacklog = this.chunks.length - 1 - this.currentIndex;
        this.nextSwitchAt = newBacklog > 0 ? now + this.calcDwellMs(this.chunks[this.currentIndex], newBacklog) : 0;
      }
    }
  }

  if (root) {
    root.CaptionPacer = CaptionPacer;
    root.CaptionPacer.splitIntoChunks = splitIntoChunks;
    root.CaptionPacer.cleanCaptionText = cleanCaptionText;
  }
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { CaptionPacer, splitIntoChunks, cleanCaptionText };
  }
})(typeof window !== 'undefined' ? window : globalThis);
