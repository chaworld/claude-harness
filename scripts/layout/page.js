// 在頁面裡執行:收集每段看得到的文字的字級、對比、位置,以及有沒有被裁掉。
() => {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  const rgba = (color) => {
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = 'rgba(0,0,0,0)';
    ctx.fillStyle = color;
    ctx.fillRect(0, 0, 1, 1);
    const d = ctx.getImageData(0, 0, 1, 1).data;
    return [d[0], d[1], d[2], d[3] / 255];
  };
  const over = (a, b) => [0, 1, 2].map((i) => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const lum = (c) => {
    const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; };
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);
  };
  const contrast = (a, b) => {
    const x = lum(a), y = lum(b);
    return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
  };
  // 底色:往上疊到不透明為止;碰到圖片或漸層就算不出來,回 null
  const background = (el) => {
    const stack = [];
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (s.backgroundImage !== 'none') return null;
      const c = rgba(s.backgroundColor);
      if (c[3] > 0) stack.push(c);
      if (c[3] >= 0.99) break;
    }
    return stack.reverse().reduce((b, c) => over(c, b), [255, 255, 255, 1]);
  };
  // 往上找會裁切的祖先;floating 是固定或黏住的元素,本來就會蓋在別人上面
  const surroundings = (el) => {
    let clip = null, floating = false, scroll = false, ellipsis = false;
    for (let n = el; n && n !== document.body && n.nodeType === 1; n = n.parentElement) {
      const s = getComputedStyle(n);
      if (s.position === 'fixed' || s.position === 'sticky') floating = true;
      if (/auto|scroll/.test(s.overflowX + s.overflowY)) scroll = true;
      if (!scroll && /hidden|clip/.test(s.overflowX + s.overflowY) && !(n instanceof SVGElement)) {
        const r = n.getBoundingClientRect();
        clip = clip
          ? { l: Math.max(clip.l, r.left), t: Math.max(clip.t, r.top), r: Math.min(clip.r, r.right), b: Math.min(clip.b, r.bottom) }
          : { l: r.left, t: r.top, r: r.right, b: r.bottom };
        if (s.textOverflow === 'ellipsis' || s.webkitLineClamp !== 'none') ellipsis = true;
      }
    }
    return { clip, floating, scroll, ellipsis };
  };

  const texts = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const text = node.textContent.trim().replace(/\s+/g, ' ');
    const el = node.parentElement;
    if (!text || !el || ['SCRIPT', 'STYLE', 'NOSCRIPT', 'TITLE', 'DESC', 'OPTION', 'TEMPLATE'].includes(el.tagName.toUpperCase())) continue;
    if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true })) continue;
    const range = document.createRange();
    range.selectNodeContents(node);
    let rects = [...range.getClientRects()].filter((r) => r.width > 1 && r.height > 1);
    if (!rects.length) continue;
    const style = getComputedStyle(el);
    const svg = !!el.closest('svg');
    let size = parseFloat(style.fontSize), rotated = false;
    if (svg && el.getScreenCTM) {
      const m = el.getScreenCTM();
      if (m) { size *= Math.hypot(m.a, m.b); rotated = Math.abs(m.b) > 0.01; }
    }
    const around = surroundings(el);
    let cut = false;
    if (around.clip) {
      const c = around.clip;
      const inside = rects.filter((r) => r.right > c.l + 1 && r.left < c.r - 1 && r.bottom > c.t + 1 && r.top < c.b - 1);
      if (!inside.length) continue; // 整段都在裁切範圍外:收合起來的內容,不是破版
      // 直向少掉不到四成多半是行高造成,字沒有真的缺
      cut = inside.some((r) => r.right > c.r + 3 || r.left < c.l - 3 || r.bottom > c.b + r.height * 0.4 || r.top < c.t - r.height * 0.4);
      rects = inside;
    }
    const bg = svg ? null : background(el);
    const ink = rgba(svg ? style.fill : style.color);
    texts.push({
      text: text.slice(0, 40), chars: text.length, size: Math.round(size * 10) / 10,
      weight: +style.fontWeight || 400, svg, rotated,
      contrast: bg && ink[3] > 0 ? Math.round(contrast(over(ink, bg), bg) * 100) / 100 : null,
      ink: bg ? over(ink, bg).slice(0, 3).map(Math.round) : null,
      floating: around.floating, scroll: around.scroll, cut, ellipsis: around.ellipsis,
      rects: rects.slice(0, 40).map((r) => [r.left + scrollX, r.top + scrollY, r.right + scrollX, r.bottom + scrollY].map(Math.round)),
    });
  }

  // 固定尺寸的投影片:三個以上同樣大小、寬度 900 以上的區塊,或 class 直接叫 slide
  const slides = [...document.querySelectorAll('.slide, section, [data-slide]')]
    .filter((e) => /px$/.test(getComputedStyle(e).width) && e.offsetWidth >= 900)
    .map((e) => e.offsetWidth + 'x' + e.offsetHeight);
  const same = slides.filter((s) => s === slides[0]).length;
  const wide = [...document.body.querySelectorAll('*')].filter((e) => {
    const r = e.getBoundingClientRect();
    return r.width > 0 && r.right > innerWidth + 4 && !surroundings(e).scroll && !surroundings(e).clip;
  }).slice(0, 3).map((e) => e.tagName.toLowerCase() + (e.className && typeof e.className === 'string' ? '.' + e.className.trim().split(/\s+/)[0] : ''));
  const images = [...document.images]
    .filter((e) => e.checkVisibility({ opacityProperty: true, visibilityProperty: true }))
    .map((e) => ({ url: e.currentSrc || e.src, root: (e.getAttribute('src') || '').startsWith('/') }));
  const root = document.scrollingElement || document.documentElement;
  const hidden = /hidden|clip/.test(getComputedStyle(document.documentElement).overflowX + getComputedStyle(document.body).overflowX);
  return {
    texts, wide, images,
    overflow: hidden ? 0 : root.scrollWidth - innerWidth,
    height: root.scrollHeight,
    deck: (same >= 3 && !!document.querySelector('.slide, [data-slide]')) || !!document.querySelector('.reveal .slides'),
    slideWidth: slides.length ? parseInt(slides[0], 10) : 0,
    viewport: !!document.querySelector('meta[name=viewport]'),
    background: background(document.body),
    styles: [...document.querySelectorAll('link[rel~=stylesheet]')].map((l) => l.href),
  };
}
