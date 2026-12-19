const WP_FONT_SOURCES = {
    myanmar:     { name: 'NotoSansMyanmar', file: 'NotoSansMyanmar-Regular.ttf', url: '/static/fonts/NotoSansMyanmar-Regular.ttf', style: 'normal' },
    myanmarBold: { name: 'NotoSansMyanmar', file: 'NotoSansMyanmar-Bold.ttf',    url: '/static/fonts/NotoSansMyanmar-Bold.ttf',    style: 'bold'   },
    cjk:         { name: 'NotoSansSC', file: 'WenQuanYiZenHei-Regular.ttf', url: '/static/fonts/WenQuanYiZenHei-Regular.ttf', style: 'normal' }
};
const _wpFontBase64Cache = {};

function _wpArrayBufferToBase64(buffer) {
    let binary = '';
    const bytes = new Uint8Array(buffer);
    const chunkSize = 0x8000;
    for (let i = 0; i < bytes.length; i += chunkSize) {
        binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunkSize));
    }
    return btoa(binary);
}

async function _wpGetFontBase64(key) {
    if (_wpFontBase64Cache[key]) return _wpFontBase64Cache[key];
    const src = WP_FONT_SOURCES[key];
    const res = await fetch(src.url);
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const buf = await res.arrayBuffer();
    const b64 = _wpArrayBufferToBase64(buf);
    _wpFontBase64Cache[key] = b64;
    return b64;
}

async function _wpRegisterFont(pdf, key) {
    const src = WP_FONT_SOURCES[key];
    try {
        const b64 = await _wpGetFontBase64(key);
        pdf.addFileToVFS(src.file, b64);
        pdf.addFont(src.file, src.name, src.style);
        return true;
    } catch (e) {
        console.warn('[PDF] Unicode font unavailable (' + key + '):', e.message || e);
        return false;
    }
}

let _wpMyanmarCanvasFontPromise = null;
function _wpLoadMyanmarCanvasFonts() {
    if (_wpMyanmarCanvasFontPromise) return _wpMyanmarCanvasFontPromise;
    _wpMyanmarCanvasFontPromise = (async () => {
        if (typeof FontFace === 'undefined') return false;
        try {
            const [regB64, boldB64] = await Promise.all([
                _wpGetFontBase64('myanmar'),
                _wpGetFontBase64('myanmarBold')
            ]);
            const regFace = new FontFace('WPMyanmarCanvas', `url(data:font/truetype;base64,${regB64})`, { weight: '400' });
            const boldFace = new FontFace('WPMyanmarCanvas', `url(data:font/truetype;base64,${boldB64})`, { weight: '700' });
            await Promise.all([regFace.load(), boldFace.load()]);
            document.fonts.add(regFace);
            document.fonts.add(boldFace);
            await document.fonts.ready;
            return true;
        } catch (e) {
            console.warn('[PDF] Myanmar canvas-shaping font failed to load, falling back to vector glyphs:', e.message || e);
            return false;
        }
    })();
    return _wpMyanmarCanvasFontPromise;
}

const WP_RASTER_SCALE = 4; // supersampling factor for crisp raster text at print resolution
const WP_PT_TO_MM = 25.4 / 72;

let _wpRasterCanvas = null;
function _wpRasterCtx() {
    if (!_wpRasterCanvas) _wpRasterCanvas = document.createElement('canvas');
    return _wpRasterCanvas.getContext('2d');
}

function _wpRasterizeMyanmarRun(text, fontSizePt, bold, rgb) {
    const scalePx = Math.max(1, fontSizePt * WP_RASTER_SCALE);
    const fontStr = `${bold ? '700' : '400'} ${scalePx}px WPMyanmarCanvas, sans-serif`;

    let ctx = _wpRasterCtx();
    ctx.font = fontStr;
    const metrics = ctx.measureText(text);
    let ascent = metrics.actualBoundingBoxAscent;
    let descent = metrics.actualBoundingBoxDescent;
    if (!isFinite(ascent) || !isFinite(descent) || (ascent <= 0 && descent <= 0)) {
        ascent = scalePx * 0.9;
        descent = scalePx * 0.28;
    }
    const padX = Math.max(2, Math.ceil(scalePx * 0.05));
    const width = Math.max(1, Math.ceil(metrics.width) + padX * 2);
    const height = Math.max(1, Math.ceil(ascent + descent) + 2);

    _wpRasterCanvas.width = width;
    _wpRasterCanvas.height = height;
    ctx = _wpRasterCtx(); // resizing the canvas resets its context state
    ctx.font = fontStr;
    ctx.textBaseline = 'alphabetic';
    ctx.fillStyle = `rgb(${rgb[0]},${rgb[1]},${rgb[2]})`;
    ctx.fillText(text, padX, ascent + 1);

    return {
        dataUrl: _wpRasterCanvas.toDataURL('image/png'),
        widthMM: (width / WP_RASTER_SCALE) * WP_PT_TO_MM,
        heightMM: (height / WP_RASTER_SCALE) * WP_PT_TO_MM,
        ascentMM: ((ascent + 1) / WP_RASTER_SCALE) * WP_PT_TO_MM
    };
}
    
function _wpScriptFor(ch) {
    const code = ch.codePointAt(0);
    if ((code >= 0x1000 && code <= 0x109F) || (code >= 0xA9E0 && code <= 0xA9FF) || (code >= 0xAA60 && code <= 0xAA7F)) return 'myanmar';
    if ((code >= 0x4E00 && code <= 0x9FFF) || (code >= 0x3400 && code <= 0x4DBF) || (code >= 0xF900 && code <= 0xFAFF) || (code >= 0x3000 && code <= 0x303F) || (code >= 0xFF00 && code <= 0xFFEF)) return 'cjk';
    return 'latin';
}

function _wpStripInvisible(str) {
    return String(str == null ? '' : str).replace(/[\u200B-\u200F\u202A-\u202E\u2060-\u206F\uFEFF]/g, '');
}

function _wpTextNeedsScript(parts, script) {
    for (const t of parts) {
        if (!t) continue;
        for (const ch of String(t)) {
            if (_wpScriptFor(ch) === script) return true;
        }
    }
    return false;
}

function _wpSplitRuns(text) {
    const runs = [];
    let cur = '', curScript = null;
    for (const ch of String(text || '')) {
        let s = _wpScriptFor(ch);
        if (s === 'latin' && curScript && curScript !== 'latin' && /[\s.,:;!?()\-\/'"，。！？：；（）]/.test(ch)) {
            s = curScript;
        }
        if (curScript === null) { curScript = s; cur = ch; }
        else if (s === curScript) { cur += ch; }
        else { runs.push({ text: cur, script: curScript }); cur = ch; curScript = s; }
    }
    if (cur) runs.push({ text: cur, script: curScript });
    return runs.length ? runs : [{ text: '', script: 'latin' }];
}

/* Scans the text that's about to be printed, loads only the Unicode
   font(s) actually needed, and returns a small set of Unicode-safe
   drawing helpers bound to this pdf instance. If a font fails to load
   (offline, blocked request, etc.) that script silently falls back to
   Helvetica instead of breaking the export. */
async function wpPrepareUnicodeText(pdf, textParts) {
    // Rasterized Myanmar runs are painted as images, so they can't pick up
    // color from pdf.setFont/pdf.text the normal way — capture whatever
    // color was last set so the raster matches surrounding vector text.
    let _lastTextColor = [0, 0, 0];
    const _origSetTextColor = pdf.setTextColor.bind(pdf);
    pdf.setTextColor = function(...args) {
        if (args.length === 1 && typeof args[0] === 'number') {
            _lastTextColor = [args[0], args[0], args[0]];
        } else if (args.length >= 3 && typeof args[0] === 'number') {
            _lastTextColor = [args[0], args[1], args[2]];
        }
        return _origSetTextColor(...args);
    };

    const needMyanmar = _wpTextNeedsScript(textParts, 'myanmar');
    const needCjk = _wpTextNeedsScript(textParts, 'cjk');
    const available = { myanmar: false, myanmarCanvas: false, cjk: false };

    if (needMyanmar) {
        // Vector font is still registered — used for word-wrap/truncate
        // measurement (splitTextToSize/getTextWidth) and as a fallback if
        // canvas-font loading fails.
        const [okReg, okBold] = await Promise.all([
            _wpRegisterFont(pdf, 'myanmar'),
            _wpRegisterFont(pdf, 'myanmarBold')
        ]);
        available.myanmar = okReg || okBold;
        available.myanmarCanvas = await _wpLoadMyanmarCanvasFonts();
    }
    if (needCjk) {
        available.cjk = await _wpRegisterFont(pdf, 'cjk');
    }

    function fontForScript(script, style) {
        if (script === 'myanmar' && available.myanmar) return ['NotoSansMyanmar', style === 'bold' ? 'bold' : 'normal'];
        if (script === 'cjk' && available.cjk) return ['NotoSansSC', 'normal'];
        return ['helvetica', style || 'normal'];
    }

    // Unicode-safe drop-in for pdf.text(): splits mixed-script strings into
    // runs. Myanmar runs are rasterized through the browser's real
    // text-shaping engine and embedded as images; other scripts stay as
    // fast vector pdf.text() calls. Computes combined width itself so
    // left/center/right alignment still lines up across mixed runs.
    function text(str, x, y, opts = {}) {
        const { align = 'left', fontSize, style = 'normal' } = opts;
        const effFontSize = fontSize || 9;
        pdf.setFontSize(effFontSize);
        const runs = _wpSplitRuns(_wpStripInvisible(str));
        if (runs.length === 1 && runs[0].script === 'latin') {
            pdf.setFont('helvetica', style);
            pdf.text(runs[0].text, x, y, { align });
            return;
        }

        const runInfo = runs.map(r => {
            if (r.script === 'myanmar' && available.myanmarCanvas) {
                try {
                    const raster = _wpRasterizeMyanmarRun(r.text, effFontSize, style === 'bold', _lastTextColor);
                    return { raster, widthMM: raster.widthMM };
                } catch (e) {
                    console.warn('[PDF] Myanmar rasterization failed, falling back to vector glyphs:', e.message || e);
                }
            }
            const [fname, fstyle] = fontForScript(r.script, style);
            pdf.setFont(fname, fstyle);
            pdf.setFontSize(effFontSize);
            return { run: r, widthMM: pdf.getTextWidth(r.text) };
        });

        const totalWidth = runInfo.reduce((a, b) => a + b.widthMM, 0);
        let curX = x;
        if (align === 'right') curX = x - totalWidth;
        else if (align === 'center') curX = x - totalWidth / 2;

        runInfo.forEach(info => {
            if (info.raster) {
                try {
                    pdf.addImage(info.raster.dataUrl, 'PNG', curX, y - info.raster.ascentMM, info.raster.widthMM, info.raster.heightMM, undefined, 'FAST');
                } catch (e) {}
            } else {
                const [fname, fstyle] = fontForScript(info.run.script, style);
                pdf.setFont(fname, fstyle);
                pdf.setFontSize(effFontSize);
                pdf.text(info.run.text, curX, y);
            }
            curX += info.widthMM;
        });
    }

    function dominantScript(str) {
        for (const ch of String(str || '')) {
            const s = _wpScriptFor(ch);
            if (s !== 'latin') return s;
        }
        return 'latin';
    }

    // Word-wraps using the vector font's metrics (fine for wrapping — only
    // final draw needs the shaped raster).
    function lines(str, maxWidth, fontSize) {
        const clean = _wpStripInvisible(str);
        const script = dominantScript(clean);
        const [fname, fstyle] = fontForScript(script, 'normal');
        pdf.setFont(fname, fstyle);
        pdf.setFontSize(fontSize);
        return pdf.splitTextToSize(clean, maxWidth);
    }

    function truncateToWidth(str, maxWidth, fontSize, style) {
        const s = _wpStripInvisible(str);
        const script = dominantScript(s);
        const [fname, fstyle] = fontForScript(script, style);
        pdf.setFont(fname, fstyle);
        pdf.setFontSize(fontSize);
        if (pdf.getTextWidth(s) <= maxWidth) return s;
        const ellipsisW = pdf.getTextWidth('\u2026');
        let lo = 0, hi = s.length;
        while (lo < hi) {
            const mid = Math.ceil((lo + hi) / 2);
            if (pdf.getTextWidth(s.slice(0, mid)) + ellipsisW <= maxWidth) lo = mid; else hi = mid - 1;
        }
        return lo > 0 ? s.slice(0, lo) + '\u2026' : '\u2026';
    }

    function textClipped(str, x, y, maxWidth, opts = {}) {
        const truncated = truncateToWidth(str, maxWidth, opts.fontSize || 9, opts.style);
        text(truncated, x, y, opts);
    }

    function drawLines(linesArr, x, y, opts = {}) {
        const { fontSize, lineHeight, style = 'normal' } = opts;
        const lh = lineHeight || (fontSize ? fontSize * 0.45 : 4);
        (linesArr || []).forEach((ln, i) => text(ln, x, y + i * lh, { fontSize, style }));
    }

    return { text, textClipped, lines, drawLines, fontForScript, available };
}


/* ===== Fast native-PDF order export (no html2canvas) =====
   Renders the same "order card" look as the Daily Records page directly
   with jsPDF's own drawing primitives (text + images) instead of
   screenshotting DOM nodes with html2canvas. This is what keeps large
   exports (a full month or year, hundreds of orders) fast:
     - no per-card DOM rasterization (the slow part of the old approach)
     - every image is pre-fetched in parallel, as a small Cloudinary
       thumbnail, before any drawing starts
     - drawing text/rectangles with jsPDF is essentially instant, so once
       images are loaded, hundreds of pages build in a couple of seconds */

async function fetchOrdersForExport(params) {
    const url = '/api/export_orders?' + new URLSearchParams(params).toString();
    const res = await fetch(url, { credentials: 'same-origin' });
    if (!res.ok) throw new Error('Failed to load export data (HTTP ' + res.status + ')');
    return res.json();
}

function wpCloudinaryThumb(url, size) {
    if (!url || url.indexOf('/upload/') === -1) return url;
    return url.replace('/upload/', `/upload/w_${size},h_${size},c_fill,q_auto,f_jpg/`);
}

function _wpLoadImage(url) {
    return new Promise((resolve) => {
        if (!url) { resolve(null); return; }
        const img = new Image();
        img.crossOrigin = 'anonymous';
        img.onload = () => resolve(img);
        img.onerror = () => resolve(null); // one bad image should never fail the whole export
        img.src = url;
    });
}

// Small concurrency pool: loads many images in parallel (fast) without
// firing hundreds of simultaneous requests at once (which tends to be
// *slower* in practice, not faster, once you exceed the browser's
// effective per-host connection limit).
async function _wpPreloadImages(urls, onProgress, concurrency = 10) {
    const map = new Map();
    const unique = [...new Set(urls.filter(Boolean))];
    let done = 0;
    const queue = unique.slice();
    async function worker() {
        while (queue.length) {
            const url = queue.shift();
            const img = await _wpLoadImage(wpCloudinaryThumb(url, 240));
            map.set(url, img);
            done++;
            if (onProgress) onProgress(done, unique.length);
        }
    }
    await Promise.all(Array.from({ length: Math.min(concurrency, Math.max(unique.length, 1)) }, worker));
    return map;
}

/**
 * Renders a jsPDF document of order cards, grouped by day, matching the
 * visual language of the on-page order-card grid (2 columns, cake + flower
 * thumbnails, size/remarks, time/address footer) — and saves it.
 *
 * @param {Object} opts
 * @param {Array}  opts.ordersByDay  Same shape as /api/export_orders' orders_by_day.
 * @param {String} opts.filename
 * @param {Boolean} opts.showPayment Whether to print totals + paid/unpaid badges.
 * @param {String} [opts.emptyMessage]
 * @param {Function} [opts.onProgress] (loadedImages, totalImages) => void
 */
async function renderOrderCardsPDF(opts) {
    const { ordersByDay, filename, showPayment, emptyMessage, onProgress, periodLabel } = opts;
    if (typeof window.jspdf === 'undefined') {
        alert('PDF 组件加载失败，请检查网络连接后重试。\n(PDF library failed to load — check your network connection and try again.)');
        return;
    }
    const { jsPDF } = window.jspdf;
    const pdf = new jsPDF({ orientation: 'portrait', unit: 'mm', format: 'a4' });

    const pageW = 210, pageH = 297, margin = 12;
    const usableW = pageW - margin * 2;
    const usableH = pageH - margin * 2;
    const thumb = 15;      // mm square thumbnail — only drawn when a photo actually exists
    const thumbGap = 2;
    const rowPad = 3;      // inner left/right padding for each order row
    const orderGap = 2;    // vertical space between one order's bottom line and the next order

    // Only fetch the Unicode font(s) this particular export actually needs
    // (e.g. a Chinese-only manager day never downloads the Myanmar font).
    const allTextParts = [periodLabel];
    (ordersByDay || []).forEach(g => (g.orders || []).forEach(o => {
        allTextParts.push(o.customer, o.address, o.source, o.delivery_fee, o.payment_date);
        (o.items || []).forEach(it => allTextParts.push(it.item_name, it.size, it.remarks));
    }));
    const T = await wpPrepareUnicodeText(pdf, allTextParts);

    const allUrls = [];
    (ordersByDay || []).forEach(g => (g.orders || []).forEach(o => (o.items || []).forEach(it => {
        if (it.image_url) allUrls.push(it.image_url);
        if (it.flower_image_url) allUrls.push(it.flower_image_url);
    })));
    const imageMap = await _wpPreloadImages(allUrls, onProgress);

    // Parses a numeric MMK amount out of the free-text delivery_fee field
    // (e.g. '15,000', '15000 ks', ''). Non-numeric/blank input -> 0.
    function _wpParseFeeAmount(value) {
        if (!value) return 0;
        const digits = String(value).replace(/[^0-9]/g, '');
        return digits ? parseInt(digits, 10) : 0;
    }

    // Grand total across every order in this export: cake/item prices
    // (order.total_price) PLUS every order's parsed delivery fee.
    let grandTotal = 0;
    (ordersByDay || []).forEach(g => (g.orders || []).forEach(o => {
        grandTotal += Number(o.total_price || 0) + _wpParseFeeAmount(o.delivery_fee);
    }));

    function textLines(text, maxWidth, size) {
        return T.lines(text, maxWidth, size);
    }

    // Only images that actually exist take up layout space — a missing
    // cake or flower photo no longer reserves an empty placeholder box.
    function itemImages(item) {
        const imgs = [];
        const cake = imageMap.get(item.image_url);
        if (cake) imgs.push(cake);
        const flower = imageMap.get(item.flower_image_url);
        if (flower) imgs.push(flower);
        return imgs;
    }

    function itemColWidth(item) {
        const imgs = itemImages(item);
        return imgs.length ? imgs.length * thumb + (imgs.length - 1) * thumbGap + 3 : 0;
    }

    function itemHeight(item, textW) {
        const remarkLines = (item.remarks && item.remarks !== '-') ? textLines(item.remarks, textW, 8) : [];
        const textH = 8 + remarkLines.length * 3.6;
        const imgs = itemImages(item);
        return Math.max(textH, imgs.length ? thumb : 0) + 1;
    }

    const HEADER_H = 9; // customer+total line, source+payment line
    const DAY_HEADER_H = 11; // lighter (non-black-bar) day-group header + rule

    function measureOrder(order) {
        const items = order.items || [];
        let h = HEADER_H;
        items.forEach((item) => {
            const textW = usableW - rowPad * 2 - itemColWidth(item);
            h += itemHeight(item, textW) + 1.2;
        });
        h += 4.5; // footer line (time / address / delivery fee)
        return h + orderGap; // breathing room before the separator line
    }

    function drawOrder(y, order) {
        const x = margin + rowPad;
        const w = usableW - rowPad * 2;
        let cy = y + 4;

        pdf.setTextColor(28, 25, 23);
        T.text(String(order.customer || ''), x, cy, { fontSize: 11, style: 'bold' });
        if (showPayment) {
            pdf.setFont(undefined, 'bold');
            pdf.setFontSize(10);
            pdf.setTextColor(28, 25, 23);
            pdf.text(`${Number(order.total_price || 0).toLocaleString()} MMK`, x + w, cy, { align: 'right' });
            pdf.setFont(undefined, 'normal');
        }
        cy += 4.3;

        pdf.setTextColor(150, 145, 140);
        T.text(`Source: ${order.source || '-'}`, x, cy, { fontSize: 8 });
        if (showPayment) {
            pdf.setFontSize(7.5);
            const paidColor = order.is_paid ? [4, 120, 87] : [180, 83, 9];
            pdf.setTextColor(paidColor[0], paidColor[1], paidColor[2]);
            const payLabel = order.is_paid ? ('Paid' + (order.payment_date ? ' · ' + order.payment_date : '')) : 'Unpaid';
            pdf.text(payLabel, x + w, cy, { align: 'right' });
        }
        cy += 4.4;

        (order.items || []).forEach((item) => {
            const imgs = itemImages(item);
            const imgColW = itemColWidth(item);
            const textX = x + imgColW;
            const textW = w - imgColW;
            const rowTop = cy;

            imgs.forEach((img, i) => {
                try { pdf.addImage(img, 'JPEG', x + i * (thumb + thumbGap), rowTop, thumb, thumb, undefined, 'FAST'); } catch (e) {}
            });

            let ty = rowTop + 3.2;
            const priceStr = (showPayment && item.price) ? `${Number(item.price).toLocaleString()} MMK` : '';
            const nameW = priceStr ? textW - 24 : textW;
            const nameLine = (item.item_name || 'Item') + (item.size && item.size !== '-' ? `  (${item.size})` : '');
            pdf.setTextColor(28, 25, 23);
            T.textClipped(nameLine, textX, ty, nameW, { fontSize: 9, style: 'bold' });
            if (priceStr) {
                pdf.setTextColor(87, 83, 78);
                T.text(priceStr, textX + textW, ty, { fontSize: 8, align: 'right' });
            }
            ty += 4;

            if (item.remarks && item.remarks !== '-') {
                pdf.setTextColor(190, 18, 60);
                const l = textLines(item.remarks, textW, 8);
                T.drawLines(l, textX, ty, { fontSize: 8, lineHeight: 3.6 });
                ty += l.length * 3.6;
            }

            cy = rowTop + itemHeight(item, textW) + 1.2;
        });

        cy += 1;
        pdf.setTextColor(120, 113, 108);
        const feeStr = (order.delivery_fee && order.delivery_fee !== '') ? `   ·   Delivery: ${order.delivery_fee}` : '';
        const footerLine = `${order.time || '-'}   ·   ${order.address || '-'}${feeStr}`;
        T.textClipped(footerLine, x, cy + 3, w, { fontSize: 7.5 });

        return cy + 4.5;
    }

    let curY = margin;

    // ===== Report header (first page only) =====
    pdf.setTextColor(28, 25, 23);
    pdf.setFontSize(16);
    pdf.setFont('helvetica', 'bold');
    pdf.text('Memory Cake', margin, curY + 6);
    pdf.setFont('helvetica', 'normal');
    pdf.setFontSize(9.5);
    pdf.setTextColor(120, 113, 108);
    T.text(`Order Report${periodLabel ? ' \u2014 ' + periodLabel : ''}`, margin, curY + 11.5, { fontSize: 9.5 });

    // Grand-total highlight box — top-right corner, visible at a glance.
    // Only shown when prices are visible at all (manager view).
    let headerBottom = curY + 15;
    if (showPayment) {
        const boxW = 62, boxH = 19;
        const boxX = margin + usableW - boxW;
        const boxY = curY - 1;
        pdf.setFillColor(5, 150, 105); // emerald — matches the app's accent color
        pdf.roundedRect(boxX, boxY, boxW, boxH, 3, 3, 'F');
        pdf.setFont('helvetica', 'normal');
        pdf.setFontSize(6.8);
        pdf.setTextColor(209, 250, 229);
        pdf.text('TOTAL (CAKE + DELIVERY)', boxX + boxW / 2, boxY + 6.5, { align: 'center' });
        pdf.setFont('helvetica', 'bold');
        pdf.setFontSize(13);
        pdf.setTextColor(255, 255, 255);
        pdf.text(`${grandTotal.toLocaleString()} MMK`, boxX + boxW / 2, boxY + 14.5, { align: 'center' });
        pdf.setFont('helvetica', 'normal');
        headerBottom = Math.max(headerBottom, boxY + boxH + 2);
    }

    pdf.setDrawColor(225, 222, 219);
    pdf.line(margin, headerBottom, margin + usableW, headerBottom);
    curY = headerBottom + 5;

    let anyOrder = false;

    (ordersByDay || []).forEach((group) => {
        const orders = group.orders || [];
        const firstOrderH = orders.length ? measureOrder(orders[0]) : 0;
        const neededH = DAY_HEADER_H + firstOrderH;

        if (curY > margin && curY + neededH > margin + usableH) {
            pdf.addPage();
            curY = margin;
        }

        // Lighter day-group header — no black bar, just bold date text,
        // a right-aligned summary, and a thin rule underneath.
        pdf.setTextColor(28, 25, 23);
        pdf.setFont(undefined, 'bold');
        pdf.setFontSize(10.5);
        pdf.text(String(group.date_display || group.date || ''), margin, curY + 4.5);
        pdf.setFont(undefined, 'normal');
        pdf.setFontSize(8);
        pdf.setTextColor(120, 113, 108);
        const meta = showPayment
            ? `${group.order_count} orders  \u00b7  ${Number(group.day_total || 0).toLocaleString()} MMK`
            : `${group.order_count} orders`;
        pdf.text(meta, margin + usableW, curY + 4.5, { align: 'right' });
        curY += 6.5;
        pdf.setDrawColor(214, 211, 209);
        pdf.setLineWidth(0.4);
        pdf.line(margin, curY, margin + usableW, curY);
        curY += 4.5;

        orders.forEach((order) => {
            anyOrder = true;
            const rowH = measureOrder(order);

            if (curY + rowH > margin + usableH) {
                pdf.addPage();
                curY = margin;
            }

            const bottomY = drawOrder(curY, order);
            pdf.setDrawColor(235, 233, 231);
            pdf.line(margin, bottomY + 1.5, margin + usableW, bottomY + 1.5);
            curY = bottomY + orderGap;
        });

        curY += 4;
    });

    if (!anyOrder) {
        pdf.setFontSize(12);
        pdf.setTextColor(80, 80, 80);
        pdf.text(emptyMessage || 'No records found for the selected period.', margin, curY + 6);
    }

    pdf.save(filename);
}
// Chart.js renders its canvas backing store at `options.devicePixelRatio`
// (defaulting to the screen's own DPR, often 1-2 on desktop). Exporting
// straight from that canvas and stretching it to fill a PDF page is what
// made the chart images blurry. This temporarily bumps just the backing
// resolution — not the on-screen CSS size, so nothing visibly jumps — grabs
// a crisp PNG, then restores the original resolution.
function _wpCaptureChartHiRes(chart, targetDPR = 3) {
    const originalDPR = chart.options.devicePixelRatio || window.devicePixelRatio || 1;
    try {
        chart.options.devicePixelRatio = targetDPR;
        chart.resize();
        return chart.canvas.toDataURL('image/png', 1.0);
    } finally {
        chart.options.devicePixelRatio = originalDPR;
        chart.resize();
    }
}

/**
 *
 * @param {Object} opts
 * @param {String} opts.periodLabel
 * @param {String} opts.viewMode          'month' | 'year'
 * @param {Number} opts.totalRevenue
 * @param {Number} opts.totalOrders
 * @param {Number} opts.avgTicket
 * @param {Number} opts.uniqueCustomers
 * @param {Number} opts.estimatedProfit
 * @param {Number} opts.profitMargin
 * @param {Number} opts.refundRate
 * @param {Number} opts.canceledOrders
 * @param {Number} opts.itemsPerOrder
 * @param {Array}  opts.channels          [{name, revenue, percentage}]
 * @param {Array}  opts.topItems          [{name, sizes, count, revenue}]
 * @param {Array}  opts.topCustomers      [{name, source, orders, revenue}]
 * @param {String} opts.filename
 */
async function renderMonthlyReportPDF(opts) {
    if (typeof window.jspdf === 'undefined') {
        alert('PDF 组件加载失败，请检查网络连接后重试。\n(PDF library failed to load — check your network connection and try again.)');
        return;
    }
    const { jsPDF } = window.jspdf;
    const pdf = new jsPDF({ orientation: 'portrait', unit: 'mm', format: 'a4' });
    const pageW = 210, pageH = 297, margin = 12, usableW = pageW - margin * 2;

    const textParts = [
        opts.periodLabel,
        ...(opts.channels || []).map(c => c.name),
        ...(opts.topItems || []).flatMap(i => [i.name, i.sizes]),
        ...(opts.topCustomers || []).flatMap(c => [c.name, c.source])
    ];
    const T = await wpPrepareUnicodeText(pdf, textParts);

    function ensureSpace(need, y) {
        if (y + need > pageH - margin) { pdf.addPage(); return margin; }
        return y;
    }

    let y = margin;

    // Header
    pdf.setTextColor(28, 25, 23);
    pdf.setFontSize(18);
    pdf.setFont('helvetica', 'bold');
    pdf.text('Memory Cake', margin, y + 6);
    pdf.setFont('helvetica', 'normal');
    pdf.setFontSize(10);
    pdf.setTextColor(120, 113, 108);
    const reportTitle = opts.viewMode === 'year' ? 'Annual Business Report' : 'Monthly Business Report';
    pdf.text(`${reportTitle} \u2014 ${opts.periodLabel}`, margin, y + 12);
    y += 18;
    pdf.setDrawColor(225, 222, 219);
    pdf.line(margin, y, pageW - margin, y);
    y += 8;

    // Summary metric cards
    const metrics = [
        ['Gross Revenue', `${Number(opts.totalRevenue || 0).toLocaleString()} MMK`],
        ['Completed Orders', `${opts.totalOrders || 0}`],
        ['Average Ticket', `${Number(opts.avgTicket || 0).toLocaleString()} MMK`],
        ['Active Customers', `${opts.uniqueCustomers || 0}`],
        ['Est. Gross Profit', `${Number(opts.estimatedProfit || 0).toLocaleString()} MMK`],
        ['Profit Margin', `${opts.profitMargin || 0}%`],
        ['Void Rate', `${opts.refundRate || 0}% (${opts.canceledOrders || 0})`],
        ['Items / Order', `${opts.itemsPerOrder || 0}`]
    ];
    const mCols = 4, mGap = 4;
    const mW = (usableW - mGap * (mCols - 1)) / mCols, mH = 20;
    metrics.forEach((m, i) => {
        const col = i % mCols, row = Math.floor(i / mCols);
        const mx = margin + col * (mW + mGap), my = y + row * (mH + mGap);
        pdf.setDrawColor(231, 229, 228);
        pdf.roundedRect(mx, my, mW, mH, 2, 2, 'S');
        pdf.setFont('helvetica', 'normal');
        pdf.setFontSize(7);
        pdf.setTextColor(168, 162, 158);
        pdf.text(m[0].toUpperCase(), mx + 3, my + 6);
        pdf.setFontSize(10.5);
        pdf.setTextColor(28, 25, 23);
        pdf.setFont('helvetica', 'bold');
        pdf.text(m[1], mx + 3, my + 14);
    });
    pdf.setFont('helvetica', 'normal');
    y += Math.ceil(metrics.length / mCols) * (mH + mGap) + 6;

    // Charts — captured straight from the live Chart.js canvases
    const chartDefs = [
        { id: 'revenueTrendChart', label: opts.viewMode === 'year' ? 'Monthly Revenue Trend' : 'Daily Revenue Trend', widthFrac: 1 },
        { id: 'weekdayChart', label: 'Weekly Sales Pattern', widthFrac: 0.68 },
        { id: 'customerChart', label: 'Customer Retention', widthFrac: 0.5 }
    ];
    for (const def of chartDefs) {
        const canvas = document.getElementById(def.id);
        if (!canvas) continue;
        const chartInstance = window.mcCharts && window.mcCharts[def.id];
        let imgData;
        try {
            imgData = chartInstance ? _wpCaptureChartHiRes(chartInstance) : canvas.toDataURL('image/png', 1.0);
        } catch (e) { continue; }
        const chartW = usableW * def.widthFrac;
        const chartH = chartW * (canvas.height / canvas.width);
        const chartX = margin + (usableW - chartW) / 2;
        y = ensureSpace(chartH + 12, y);
        pdf.setFontSize(10);
        pdf.setTextColor(28, 25, 23);
        pdf.setFont('helvetica', 'bold');
        pdf.text(def.label, margin, y + 4);
        pdf.setFont('helvetica', 'normal');
        y += 7;
        try { pdf.addImage(imgData, 'PNG', chartX, y, chartW, chartH, undefined, 'FAST'); } catch (e) {}
        y += chartH + 8;
    }

    // Channel breakdown
    y = ensureSpace(20, y);
    pdf.setFontSize(12);
    pdf.setFont('helvetica', 'bold');
    pdf.setTextColor(28, 25, 23);
    pdf.text('Channel Breakdown', margin, y + 5);
    pdf.setFont('helvetica', 'normal');
    y += 10;
    (opts.channels || []).forEach((c) => {
        y = ensureSpace(12, y);
        pdf.setTextColor(68, 64, 60);
        T.text(c.name, margin, y + 4, { fontSize: 9 });
        pdf.setTextColor(28, 25, 23);
        pdf.text(`${Number(c.revenue || 0).toLocaleString()} MMK (${c.percentage || 0}%)`, pageW - margin, y + 4, { align: 'right' });
        pdf.setFillColor(240, 239, 237);
        pdf.rect(margin, y + 6, usableW, 2, 'F');
        pdf.setFillColor(41, 37, 36);
        pdf.rect(margin, y + 6, usableW * Math.min(100, Math.max(0, c.percentage || 0)) / 100, 2, 'F');
        y += 12;
    });
    if (!(opts.channels || []).length) {
        pdf.setFontSize(9);
        pdf.setTextColor(168, 162, 158);
        pdf.text('No channel data for this period.', margin, y + 4);
        y += 10;
    }
    y += 4;

    // Top Selling Items always starts on its own page — the table can run
    // long, and letting it start wherever the channel breakdown happens to
    // end left the header stranded alone at the bottom of a page with the
    // rows spilling onto the next one.
    pdf.addPage();
    y = margin;
    pdf.setFontSize(12);
    pdf.setFont('helvetica', 'bold');
    pdf.setTextColor(28, 25, 23);
    pdf.text('Top Selling Items', margin, y + 5);
    pdf.setFont('helvetica', 'normal');
    y += 9;
    const itemCols = [margin, margin + 10, margin + 90, margin + 148, pageW - margin];
    const itemColGap = 3;
    pdf.setFontSize(8);
    pdf.setTextColor(168, 162, 158);
    pdf.text('#', itemCols[0], y);
    pdf.text('Item', itemCols[1], y);
    pdf.text('Sizes', itemCols[2], y);
    pdf.text('Sold', itemCols[3], y);
    pdf.text('Revenue', itemCols[4], y, { align: 'right' });
    y += 3;
    pdf.setDrawColor(231, 229, 228);
    pdf.line(margin, y, pageW - margin, y);
    y += 5;
    (opts.topItems || []).forEach((item, i) => {
        y = ensureSpace(6, y);
        pdf.setFontSize(8.5);
        pdf.setTextColor(28, 25, 23);
        pdf.text(String(i + 1), itemCols[0], y);
        T.textClipped(item.name, itemCols[1], y, itemCols[2] - itemCols[1] - itemColGap, { fontSize: 8.5 });
        pdf.setTextColor(120, 113, 108);
        T.textClipped(item.sizes || '-', itemCols[2], y, itemCols[3] - itemCols[2] - itemColGap, { fontSize: 8.5 });
        pdf.setTextColor(28, 25, 23);
        pdf.text(String(item.count || 0), itemCols[3], y);
        pdf.text(`${Number(item.revenue || 0).toLocaleString()} MMK`, itemCols[4], y, { align: 'right' });
        y += 6;
    });
    if (!(opts.topItems || []).length) {
        pdf.setFontSize(9);
        pdf.setTextColor(168, 162, 158);
        pdf.text('No item sales for this period.', margin, y);
        y += 8;
    }
    y += 6;

    // Top customers table
    y = ensureSpace(20, y);
    pdf.setFontSize(12);
    pdf.setFont('helvetica', 'bold');
    pdf.setTextColor(28, 25, 23);
    pdf.text('Top Customers', margin, y + 5);
    pdf.setFont('helvetica', 'normal');
    y += 9;
    const custCols = [margin, margin + 10, margin + 90, margin + 148, pageW - margin];
    const custColGap = 3;
    pdf.setFontSize(8);
    pdf.setTextColor(168, 162, 158);
    pdf.text('#', custCols[0], y);
    pdf.text('Customer', custCols[1], y);
    pdf.text('Source', custCols[2], y);
    pdf.text('Orders', custCols[3], y);
    pdf.text('Revenue', custCols[4], y, { align: 'right' });
    y += 3;
    pdf.line(margin, y, pageW - margin, y);
    y += 5;
    (opts.topCustomers || []).forEach((c, i) => {
        y = ensureSpace(6, y);
        pdf.setFontSize(8.5);
        pdf.setTextColor(28, 25, 23);
        pdf.text(String(i + 1), custCols[0], y);
        T.textClipped(c.name, custCols[1], y, custCols[2] - custCols[1] - custColGap, { fontSize: 8.5 });
        pdf.setTextColor(120, 113, 108);
        T.textClipped(c.source || '-', custCols[2], y, custCols[3] - custCols[2] - custColGap, { fontSize: 8.5 });
        pdf.setTextColor(28, 25, 23);
        pdf.text(String(c.orders || 0), custCols[3], y);
        pdf.text(`${Number(c.revenue || 0).toLocaleString()} MMK`, custCols[4], y, { align: 'right' });
        y += 6;
    });
    if (!(opts.topCustomers || []).length) {
        pdf.setFontSize(9);
        pdf.setTextColor(168, 162, 158);
        pdf.text('No customer data for this period.', margin, y);
    }

    pdf.save(opts.filename);
}


async function renderIncomeReportPDF(opts) {
    if (typeof window.jspdf === 'undefined') {
        alert('PDF 组件加载失败，请检查网络连接后重试。\n(PDF library failed to load — check your network connection and try again.)');
        return;
    }
    const { jsPDF } = window.jspdf;
    const pdf = new jsPDF({ orientation: 'portrait', unit: 'mm', format: 'a4' });
    const pageW = 210, pageH = 297, margin = 12, usableW = pageW - margin * 2;

    const rows = opts.rows || [];
    const textParts = [
        opts.periodLabel,
        ...rows.flatMap(r => [r.customer, r.delivery_fee])
    ];
    const T = await wpPrepareUnicodeText(pdf, textParts);

    // Preload each row's cake thumbnail (same field the on-page Income
    // list uses) as a small Cloudinary-resized image, same pattern as the
    // Daily Records order-card PDF export.
    const imageMap = await _wpPreloadImages(rows.map(r => r.cake_img).filter(Boolean), null);

    function ensureSpace(need, y) {
        if (y + need > pageH - margin) { pdf.addPage(); return margin; }
        return y;
    }

    let y = margin;

    // Header
    pdf.setTextColor(28, 25, 23);
    pdf.setFontSize(18);
    pdf.setFont('helvetica', 'bold');
    pdf.text('Memory Cake', margin, y + 6);
    pdf.setFont('helvetica', 'normal');
    pdf.setFontSize(10);
    pdf.setTextColor(120, 113, 108);
    const basisLabel = opts.dateBasis === 'order' ? 'By Order Date' : 'By Payment Date';
    pdf.text(`Income Report \u2014 ${opts.periodLabel} (${basisLabel})`, margin, y + 12);
    y += 18;
    pdf.setDrawColor(225, 222, 219);
    pdf.line(margin, y, pageW - margin, y);
    y += 8;

    // Summary metric cards
    const metrics = [
        ['Total Income', `${Number(opts.totalIncome || 0).toLocaleString()} MMK`],
        ['Cake Total', `${Number(opts.totalCakePrice || 0).toLocaleString()} MMK`],
        ['Delivery Fee Total', `${Number(opts.totalDeliveryFee || 0).toLocaleString()} MMK`],
        ['Paid Orders', `${rows.length}`]
    ];
    const mCols = 4, mGap = 4;
    const mW = (usableW - mGap * (mCols - 1)) / mCols, mH = 20;
    metrics.forEach((m, i) => {
        const mx = margin + i * (mW + mGap), my = y;
        pdf.setDrawColor(231, 229, 228);
        pdf.roundedRect(mx, my, mW, mH, 2, 2, 'S');
        pdf.setFont('helvetica', 'normal');
        pdf.setFontSize(7);
        pdf.setTextColor(168, 162, 158);
        pdf.text(m[0].toUpperCase(), mx + 3, my + 6);
        pdf.setFontSize(10.5);
        pdf.setTextColor(28, 25, 23);
        pdf.setFont('helvetica', 'bold');
        pdf.text(m[1], mx + 3, my + 14);
    });
    pdf.setFont('helvetica', 'normal');
    y += mH + 10;

    // Table
    pdf.setFontSize(12);
    pdf.setFont('helvetica', 'bold');
    pdf.setTextColor(28, 25, 23);
    pdf.text('Income Detail', margin, y + 5);
    pdf.setFont('helvetica', 'normal');
    y += 9;

    const thumb = 10; // mm square cake thumbnail
    const xPhoto = margin;
    const xDate = margin + thumb + 3;
    const xCustomer = xDate + 20;
    const xPriceEnd = margin + 122;   // right-aligned
    const xDeliveryEnd = margin + 150; // right-aligned
    const xPaidOn = margin + 156;
    const xMethodEnd = pageW - margin; // right-aligned
    const colGap = 3;
    const rowH = thumb + 2; // row height now driven by the thumbnail size

    pdf.setFontSize(8);
    pdf.setTextColor(168, 162, 158);
    pdf.text('Photo', xPhoto, y);
    pdf.text('Date', xDate, y);
    pdf.text('Customer', xCustomer, y);
    pdf.text('Price', xPriceEnd, y, { align: 'right' });
    pdf.text('Delivery', xDeliveryEnd, y, { align: 'right' });
    pdf.text('Paid On', xPaidOn, y);
    pdf.text('Method', xMethodEnd, y, { align: 'right' });
    y += 3;
    pdf.setDrawColor(231, 229, 228);
    pdf.line(margin, y, pageW - margin, y);
    y += 4;

    rows.forEach((r) => {
        y = ensureSpace(rowH + 2, y);

        const rowTop = y;
        const textMidY = rowTop + thumb / 2 + 1.5; // vertically center text against the thumbnail

        const img = r.cake_img ? imageMap.get(r.cake_img) : null;
        if (img) {
            try { pdf.addImage(img, 'JPEG', xPhoto, rowTop, thumb, thumb, undefined, 'FAST'); } catch (e) {}
        } else {
            pdf.setDrawColor(231, 229, 228);
            pdf.setFillColor(250, 250, 249);
            pdf.roundedRect(xPhoto, rowTop, thumb, thumb, 1.5, 1.5, 'FD');
        }

        pdf.setFontSize(8.5);
        pdf.setTextColor(28, 25, 23);
        pdf.text(String(r.date || ''), xDate, textMidY);
        T.textClipped(r.customer || '', xCustomer, textMidY, xPriceEnd - xCustomer - colGap, { fontSize: 8.5 });
        pdf.setTextColor(28, 25, 23);
        pdf.text(Number(r.price || 0).toLocaleString(), xPriceEnd, textMidY, { align: 'right' });
        pdf.setTextColor(120, 113, 108);
        T.textClipped(r.delivery_fee || '-', xDeliveryEnd, textMidY, xDeliveryEnd - xPriceEnd - colGap, { fontSize: 8.5, align: 'right' });
        pdf.setTextColor(4, 120, 87);
        pdf.text(String(r.payment_date || '-'), xPaidOn, textMidY);
        const methodLabel = r.payment_method === 'cash' ? 'Cash'
            : r.payment_method === 'kpay' ? 'KPay'
            : r.payment_method === 'kyopay' ? 'Kyo Pay'
            : (r.payment_method ? 'Other' : '-');
        pdf.setTextColor(120, 113, 108);
        pdf.text(methodLabel, xMethodEnd, textMidY, { align: 'right' });

        y = rowTop + rowH;
        pdf.setDrawColor(243, 242, 240);
        pdf.line(margin, y, pageW - margin, y);
        y += 2;
    });

    if (!rows.length) {
        pdf.setFontSize(9);
        pdf.setTextColor(168, 162, 158);
        pdf.text('No paid orders for this period.', margin, y);
    }

    pdf.save(opts.filename);
}
    
