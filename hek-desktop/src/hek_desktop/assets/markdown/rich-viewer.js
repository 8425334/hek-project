/* Interactive enhancements for the HEK Desktop Markdown reader. */
(function () {
  'use strict';

  var config = window.HEK_VIEWER_CONFIG || {};
  var labels = config.labels || {};

  function fallbackCopy(text) {
    var area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', 'readonly');
    area.style.position = 'fixed';
    area.style.left = '-9999px';
    area.style.top = '0';
    document.body.appendChild(area);
    area.select();
    try {
      document.execCommand('copy');
    } catch (err) {
      /* ignore */
    }
    document.body.removeChild(area);
  }

  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).catch(function () {
        fallbackCopy(text);
      });
    }
    fallbackCopy(text);
    return Promise.resolve();
  }

  function setupCopyButtons() {
    document.querySelectorAll('.copy-btn').forEach(function (button) {
      button.addEventListener('click', function () {
        var text = button.getAttribute('data-copy-text');
        if (text === null) {
          var card = button.closest('.code-card');
          var code = card ? card.querySelector('pre code') : null;
          text = code ? code.textContent : '';
        }
        var copyLabel = labels.copy || 'Copy';
        var copiedLabel = labels.copied || 'Copied';
        copyText(text).then(function () {
          button.textContent = copiedLabel;
          button.classList.add('copied');
          window.setTimeout(function () {
            button.textContent = copyLabel;
            button.classList.remove('copied');
          }, 1600);
        });
      });
    });
  }

  function setupTables() {
    document.querySelectorAll('.markdown-body table').forEach(function (table) {
      if (table.parentElement && table.parentElement.classList.contains('table-wrap')) return;
      var wrap = document.createElement('div');
      wrap.className = 'table-wrap';
      table.parentNode.insertBefore(wrap, table);
      wrap.appendChild(table);
    });
  }

  function setupHeadingAnchors() {
    document.querySelectorAll('.markdown-body h1[id], .markdown-body h2[id], .markdown-body h3[id], .markdown-body h4[id], .markdown-body h5[id], .markdown-body h6[id]').forEach(function (heading) {
      if (heading.querySelector('.heading-anchor')) return;
      var id = heading.getAttribute('id');
      if (!id) return;
      var anchor = document.createElement('a');
      anchor.className = 'heading-anchor';
      anchor.href = '#' + id;
      anchor.setAttribute('aria-label', 'Permalink');
      anchor.textContent = '#';
      heading.appendChild(anchor);
    });
  }

  function scrollToTarget(target) {
    if (!target) return;
    target.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  function setupAnchorNavigation() {
    document.addEventListener('click', function (event) {
      var anchor = event.target && event.target.closest ? event.target.closest('a') : null;
      if (!anchor) return;
      var href = anchor.getAttribute('href') || '';
      if (!href || href.charAt(0) !== '#') return;
      var id = decodeURIComponent(href.slice(1));
      var target = document.getElementById(id);
      if (!target) return;
      event.preventDefault();
      scrollToTarget(target);
      if (window.history && window.history.replaceState) {
        window.history.replaceState(null, '', '#' + id);
      }
      closeToc();
    });
  }

  var tocPanel = null;
  var tocToggle = null;
  var activeTocLink = null;

  function closeToc() {
    if (!tocPanel) return;
    tocPanel.classList.remove('open');
    if (tocToggle) tocToggle.setAttribute('aria-expanded', 'false');
  }

  function toggleToc() {
    if (!tocPanel) return;
    var open = tocPanel.classList.toggle('open');
    if (tocToggle) tocToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
  }

  function setupToc() {
    tocPanel = document.getElementById('tocPanel');
    tocToggle = document.getElementById('tocToggle');
    if (!tocPanel || !tocToggle) return;
    tocToggle.addEventListener('click', function (event) {
      event.preventDefault();
      toggleToc();
    });
    tocPanel.querySelectorAll('.toc-link').forEach(function (link) {
      link.addEventListener('click', function (event) {
        var href = link.getAttribute('href') || '';
        if (href.charAt(0) !== '#') return;
        event.preventDefault();
        var target = document.getElementById(decodeURIComponent(href.slice(1)));
        if (target) scrollToTarget(target);
        closeToc();
      });
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {
        closeToc();
        closeLightbox();
      }
    });
    setupTocHighlight();
  }

  function setupTocHighlight() {
    if (!tocPanel || !('IntersectionObserver' in window)) return;
    var links = {};
    tocPanel.querySelectorAll('.toc-link').forEach(function (link) {
      var id = decodeURIComponent((link.getAttribute('href') || '').slice(1));
      if (id) links[id] = link;
    });
    var headings = [];
    Object.keys(links).forEach(function (id) {
      var heading = document.getElementById(id);
      if (heading) headings.push(heading);
    });
    if (!headings.length) return;
    function setActive(id) {
      if (activeTocLink) activeTocLink.classList.remove('active');
      activeTocLink = links[id] || null;
      if (activeTocLink) activeTocLink.classList.add('active');
    }
    var visible = new Map();
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) visible.set(entry.target.id, entry.boundingClientRect.top);
        else visible.delete(entry.target.id);
      });
      if (!visible.size) return;
      var best = null;
      visible.forEach(function (top, id) {
        if (best === null || Math.abs(top) < Math.abs(visible.get(best))) best = id;
      });
      if (best) setActive(best);
    }, { rootMargin: '-8% 0px -72% 0px', threshold: [0, 1] });
    headings.forEach(function (heading) { observer.observe(heading); });
    setActive(headings[0].id);
  }

  var lightbox = null;

  function closeLightbox() {
    if (lightbox) lightbox.classList.remove('open');
  }

  function setupLightbox() {
    var images = document.querySelectorAll('.markdown-body img');
    if (!images.length) return;
    lightbox = document.createElement('div');
    lightbox.id = 'imgLightbox';
    var big = document.createElement('img');
    lightbox.appendChild(big);
    document.body.appendChild(lightbox);
    lightbox.addEventListener('click', closeLightbox);
    images.forEach(function (image) {
      image.addEventListener('click', function (event) {
        event.preventDefault();
        big.src = image.currentSrc || image.src;
        lightbox.classList.add('open');
      });
    });
  }

  function setupProgress() {
    var bar = document.getElementById('readProgress');
    if (!bar) return;
    function update() {
      var doc = document.documentElement;
      var max = doc.scrollHeight - window.innerHeight;
      var ratio = max > 0 ? Math.min(1, Math.max(0, window.scrollY / max)) : 0;
      bar.style.width = (ratio * 100).toFixed(2) + '%';
    }
    window.addEventListener('scroll', update, { passive: true });
    window.addEventListener('resize', update);
    update();
  }

  function renderMath() {
    if (!window.katex || !config.hasMath) return;
    var options = {
      throwOnError: false,
      strict: 'ignore',
      trust: false,
      output: 'htmlAndMathml',
      macros: { '\\RR': '\\mathbb{R}', '\\NN': '\\mathbb{N}', '\\ZZ': '\\mathbb{Z}' }
    };
    document.querySelectorAll('.math-inline, .math-block').forEach(function (node) {
      var source = node.textContent || '';
      if (!source.trim()) return;
      try {
        window.katex.render(source, node, Object.assign({}, options, {
          displayMode: node.classList.contains('math-block')
        }));
      } catch (err) {
        node.classList.add('math-error');
        node.textContent = source;
      }
    });
  }

  function renderMermaid() {
    if (!window.mermaid || !config.hasMermaid) return;
    var dark = config.theme === 'dark';
    try {
      window.mermaid.initialize({
        startOnLoad: false,
        securityLevel: 'strict',
        theme: dark ? 'dark' : 'default',
        fontFamily: getComputedStyle(document.body).getPropertyValue('--font-family') || 'sans-serif',
        themeVariables: {
          primaryColor: dark ? '#1e3152' : '#e7edfd',
          primaryTextColor: dark ? '#e6e8ec' : '#2c2c2c',
          primaryBorderColor: dark ? '#9ec2ff' : '#2f5fc4',
          lineColor: dark ? '#9ec2ff' : '#2f5fc4',
          secondaryColor: dark ? '#262a30' : '#eef1f5',
          tertiaryColor: dark ? '#1b1d20' : '#ffffff',
          background: dark ? '#1b1d20' : '#ffffff',
          mainBkg: dark ? '#1e3152' : '#e7edfd',
          nodeBorder: dark ? '#9ec2ff' : '#2f5fc4',
          clusterBkg: dark ? '#262a30' : '#f2f3f5',
          clusterBorder: dark ? '#343940' : '#e2e2e2',
          fontSize: '14px'
        },
        flowchart: { htmlLabels: true, curve: 'basis' },
        sequence: { useMaxWidth: true, mirrorActors: false },
        gantt: { useMaxWidth: true },
        mindmap: { useMaxWidth: true }
      });
    } catch (err) {
      /* ignore initialization failures and fall back to source below */
    }

    var counter = 0;
    function renderNode(node) {
      if (node.getAttribute('data-mermaid-state')) return;
      var source = node.textContent || '';
      if (!source.trim()) return;
      node.setAttribute('data-mermaid-state', 'rendering');
      counter += 1;
      var renderId = 'mermaid-' + counter;
      try {
        window.mermaid.render(renderId, source).then(function (result) {
          node.innerHTML = result.svg;
          if (result.bindFunctions) result.bindFunctions(node);
          node.setAttribute('data-mermaid-state', 'done');
        }).catch(function () {
          node.setAttribute('data-mermaid-state', 'error');
          showDiagramError(node, source);
        });
      } catch (err) {
        node.setAttribute('data-mermaid-state', 'error');
        showDiagramError(node, source);
      }
    }

    var nodes = Array.prototype.slice.call(document.querySelectorAll('.mermaid'));
    if (!nodes.length) return;
    if ('IntersectionObserver' in window) {
      var observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          observer.unobserve(entry.target);
          renderNode(entry.target);
        });
      }, { rootMargin: '320px 0px' });
      nodes.forEach(function (node) { observer.observe(node); });
    } else {
      nodes.forEach(renderNode);
    }
  }

  function showDiagramError(node, source) {
    node.classList.add('diagram-error');
    node.textContent = (labels.mermaidError || 'Diagram failed to render') + '\n' + source;
  }

  function init() {
    setupTables();
    setupHeadingAnchors();
    setupAnchorNavigation();
    setupToc();
    setupCopyButtons();
    setupLightbox();
    setupProgress();
    renderMath();
    renderMermaid();
    window.setTimeout(setupProgress, 120);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
