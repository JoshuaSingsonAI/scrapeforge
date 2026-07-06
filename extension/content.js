/**
 * content.js — ScrapeForge Chrome Extension content script.
 *
 * Key features added per user feedback:
 *  1. MULTI-HIGHLIGHT: When you hover an element, ALL similar sibling elements
 *     light up immediately (same CSS selector = entire list highlighted at once).
 *  2. AUTO-HARVEST MODE: After tagging the item-link selector on a listing page,
 *     a "Set Auto-Harvest" button lets you configure auto-scroll + auto-page
 *     so the JSON config is pre-wired for fully automated crawling.
 *  3. EasyScraper-inspired UX: inline field editing, live match count, field types.
 */

(function () {
  'use strict';

  // ── State ─────────────────────────────────────────────────────────────────
  let inspectorActive = false;
  let hoveredEl = null;
  let currentHighlighted = [];   // ALL elements highlighted on hover
  let fields = [];               // detail fields: [{field, selector, attribute, multiple}]
  let listingConfig = null;      // {selector, attribute, prefix, scroll, nextPage}
  let tooltip = null;
  let panelEl = null;
  let modalOverlay = null;
  let pendingSelector = null;

  const domainKey = 'sf_fields_' + location.hostname;
  const listingKey = 'sf_listing_' + location.hostname;
  chrome.storage.local.get([domainKey, listingKey], (res) => {
    fields = res[domainKey] || [];
    listingConfig = res[listingKey] || null;
    renderPanel();
  });

  // ── CSS Selector Generator ────────────────────────────────────────────────
  function getSelector(el) {
    if (!el || el === document.body) return 'body';

    // Prefer stable data attributes
    for (const attr of ['data-tn', 'data-testid', 'data-cy', 'data-id', 'data-item-id']) {
      const val = el.getAttribute(attr);
      if (val) return `[${attr}="${CSS.escape(val)}"]`;
    }

    if (el.id) return '#' + CSS.escape(el.id);

    const tag = el.tagName.toLowerCase();
    const cls = Array.from(el.classList)
      .filter(c => !c.match(/^(hover|active|focus|is-|has-|js-|sf-)/))
      .slice(0, 2)
      .map(c => '.' + CSS.escape(c))
      .join('');

    if (cls) {
      const sel = tag + cls;
      if (document.querySelectorAll(sel).length >= 1) return sel;
    }

    const parent = el.parentElement;
    const siblings = parent ? Array.from(parent.children).filter(s => s.tagName === el.tagName) : [];
    const idx = siblings.indexOf(el) + 1;
    const parentSel = getSelector(parent);
    return siblings.length > 1
      ? `${parentSel} > ${tag}:nth-of-type(${idx})`
      : `${parentSel} > ${tag}`;
  }

  function countMatches(selector) {
    try { return document.querySelectorAll(selector).length; } catch { return 0; }
  }

  function getAllMatches(selector) {
    try { return Array.from(document.querySelectorAll(selector)); } catch { return []; }
  }

  // ── Tooltip ───────────────────────────────────────────────────────────────
  function createTooltip() {
    tooltip = document.createElement('div');
    tooltip.id = 'sf-tooltip';
    document.body.appendChild(tooltip);
  }

  function showTooltip(selector, x, y, count) {
    if (!tooltip) return;
    const badge = count > 1 ? `✦ ${count} items` : '1 item';
    tooltip.innerHTML = `<span style="color:#00d4ff">${escHtml(selector)}</span>\n<span style="color:#22c55e">${badge} match${count !== 1 ? 'es' : ''}</span>`;
    tooltip.style.display = 'block';
    tooltip.style.left = Math.min(x + 14, window.innerWidth - 440) + 'px';
    tooltip.style.top = Math.max((y + 14), 8) + 'px';
  }

  function hideTooltip() {
    if (tooltip) tooltip.style.display = 'none';
  }

  // ── Multi-highlight ───────────────────────────────────────────────────────
  function highlightAll(selector, cssClass) {
    clearHighlight(cssClass);
    const elements = getAllMatches(selector);
    elements.forEach(el => {
      if (!el.closest('#sf-panel') && el !== tooltip) {
        el.classList.add(cssClass);
        currentHighlighted.push({ el, cls: cssClass });
      }
    });
    return elements.length;
  }

  function clearHighlight(cssClass) {
    currentHighlighted
      .filter(h => !cssClass || h.cls === cssClass)
      .forEach(h => h.el.classList.remove(h.cls));
    if (!cssClass) currentHighlighted = [];
    else currentHighlighted = currentHighlighted.filter(h => h.cls !== cssClass);
  }

  // ── Panel ─────────────────────────────────────────────────────────────────
  function createPanel() {
    panelEl = document.createElement('div');
    panelEl.id = 'sf-panel';
    document.body.appendChild(panelEl);
    renderPanel();
    setTimeout(() => panelEl.classList.add('sf-panel-open'), 50);
  }

  function renderPanel() {
    if (!panelEl) return;

    const listingBadge = listingConfig
      ? `<div class="sf-listing-badge">✦ Listing selector set (${countMatches(listingConfig.selector)} items)</div>`
      : `<div class="sf-listing-hint">💡 Tag an element on the listing page → "Set as Listing Selector"</div>`;

    panelEl.innerHTML = `
      <div id="sf-panel-header">
        <h2>🕷️ ScrapeForge</h2>
        <button id="sf-toggle-btn" class="${inspectorActive ? 'active' : ''}">
          ${inspectorActive ? 'Inspect ON' : 'Inspect OFF'}
        </button>
      </div>

      <div id="sf-panel-body">
        <div id="sf-listing-section">
          <div class="sf-section-title">LISTING PAGE</div>
          ${listingBadge}
          ${listingConfig ? `
            <div class="sf-listing-detail">
              <code>${escHtml(listingConfig.selector)}</code>
              <div class="sf-listing-meta">
                Scroll: ${listingConfig.scroll ? '✓' : '✗'} · 
                Next page: ${listingConfig.nextPage || 'none'}
              </div>
            </div>
            <button class="sf-btn-link" id="sf-edit-listing">Edit ✎</button>
            <button class="sf-btn-link" id="sf-clear-listing" style="color:#ef4444">✕ Clear</button>
          ` : ''}
        </div>

        <hr class="sf-divider" />

        <div id="sf-detail-section">
          <div class="sf-section-title">DETAIL PAGE FIELDS <span style="color:#64748b">(${fields.length})</span></div>
          <div id="sf-fields-list">
            ${fields.length === 0
        ? '<p class="sf-empty-hint">No fields yet. Enable Inspect and click any element.</p>'
        : fields.map((f, i) => `
                <div class="sf-field-item" data-idx="${i}">
                  <div class="sf-field-row">
                    <span class="sf-field-name">${escHtml(f.field)}</span>
                    <span class="sf-field-attr-badge">${escHtml(f.attribute)}</span>
                    ${f.multiple ? '<span class="sf-multi-badge">×N</span>' : ''}
                  </div>
                  <div class="sf-field-selector">${escHtml(f.selector)}</div>
                  <div class="sf-field-count">${countMatches(f.selector)} match${countMatches(f.selector) !== 1 ? 'es' : ''}</div>
                  <div class="sf-field-actions">
                    <button class="sf-btn-small sf-btn-highlight" data-idx="${i}">👁 Highlight</button>
                    <button class="sf-btn-small sf-btn-del" data-idx="${i}">✕</button>
                  </div>
                </div>
              `).join('')
      }
          </div>
        </div>
      </div>

      <div id="sf-panel-footer">
        <div id="sf-domain-info">${location.hostname}</div>
        <button id="sf-export-btn" ${(fields.length === 0 && !listingConfig) ? 'disabled' : ''}>
          ⬇ Export Config JSON
        </button>
        <button id="sf-clear-btn">Clear All</button>
      </div>
    `;

    // Bind events
    document.getElementById('sf-toggle-btn').addEventListener('click', toggleInspector);
    document.getElementById('sf-export-btn').addEventListener('click', exportConfig);
    document.getElementById('sf-clear-btn').addEventListener('click', clearAll);

    if (listingConfig) {
      document.getElementById('sf-edit-listing')?.addEventListener('click', () => openListingModal(listingConfig));
      document.getElementById('sf-clear-listing')?.addEventListener('click', () => {
        listingConfig = null;
        chrome.storage.local.remove(listingKey);
        renderPanel();
      });
    }

    panelEl.querySelectorAll('.sf-btn-del').forEach(btn => {
      btn.addEventListener('click', () => removeField(+btn.dataset.idx));
    });
    panelEl.querySelectorAll('.sf-btn-highlight').forEach(btn => {
      btn.addEventListener('click', () => {
        clearHighlight('sf-field-highlight');
        highlightAll(fields[+btn.dataset.idx].selector, 'sf-field-highlight');
        setTimeout(() => clearHighlight('sf-field-highlight'), 3000);
      });
    });
  }

  // ── Inspector ─────────────────────────────────────────────────────────────
  function toggleInspector() {
    inspectorActive = !inspectorActive;
    renderPanel();

    if (inspectorActive) {
      document.addEventListener('mouseover', onMouseOver, true);
      document.addEventListener('mouseout', onMouseOut, true);
      document.addEventListener('click', onClick, true);
      document.addEventListener('mousemove', onMouseMove, true);
    } else {
      stopInspector();
    }
  }

  function stopInspector() {
    document.removeEventListener('mouseover', onMouseOver, true);
    document.removeEventListener('mouseout', onMouseOut, true);
    document.removeEventListener('click', onClick, true);
    document.removeEventListener('mousemove', onMouseMove, true);
    clearHighlight('sf-hover');
    clearHighlight('sf-hover-all');
    hideTooltip();
    hoveredEl = null;
  }

  // ── Mouse handlers ────────────────────────────────────────────────────────
  function onMouseOver(e) {
    const el = e.target;
    if (el.closest('#sf-panel') || el.closest('#sf-modal-overlay') || el === tooltip) return;

    clearHighlight('sf-hover');
    clearHighlight('sf-hover-all');

    hoveredEl = el;
    const selector = getSelector(el);
    const count = highlightAll(selector, 'sf-hover-all');

    // Primary hover on the one under cursor
    el.classList.add('sf-hover');
    currentHighlighted.push({ el, cls: 'sf-hover' });

    showTooltip(selector, 0, 0, count);
  }

  function onMouseMove(e) {
    if (hoveredEl && !hoveredEl.closest('#sf-panel')) {
      const selector = getSelector(hoveredEl);
      const count = countMatches(selector);
      showTooltip(selector, e.clientX, e.clientY, count);
    }
  }

  function onMouseOut(e) {
    if (e.target.closest('#sf-panel') || e.target.closest('#sf-modal-overlay')) return;
    clearHighlight('sf-hover');
    clearHighlight('sf-hover-all');
    hideTooltip();
    hoveredEl = null;
  }

  function onClick(e) {
    const el = e.target;
    if (el.closest('#sf-panel') || el.closest('#sf-modal-overlay')) return;
    e.preventDefault();
    e.stopPropagation();

    pendingSelector = getSelector(el);
    const count = countMatches(pendingSelector);
    openFieldModal(pendingSelector, el, count);
  }

  // ── Field Modal ───────────────────────────────────────────────────────────
  function openFieldModal(selector, el, count) {
    if (modalOverlay) modalOverlay.remove();

    const tag = el.tagName.toLowerCase();
    let guessedAttr = 'text';
    if (tag === 'img') guessedAttr = 'src';
    if (tag === 'a') guessedAttr = 'href';
    const isMultiple = count > 1;

    modalOverlay = document.createElement('div');
    modalOverlay.id = 'sf-modal-overlay';
    modalOverlay.innerHTML = `
      <div id="sf-modal">
        <h3>Tag Element <span style="color:#22c55e;font-size:11px">✦ ${count} match${count !== 1 ? 'es' : ''}</span></h3>

        <div class="sf-match-preview">
          ${count > 1 ? `<div class="sf-all-badge">✓ All ${count} matching elements will be scraped</div>` : ''}
        </div>

        <div class="sf-modal-row">
          <label class="sf-modal-label">Field name <span style="color:#64748b">(column in CSV)</span></label>
          <input id="sf-field-name" class="sf-modal-input" placeholder="e.g. title, price, image_url" autofocus />
        </div>

        <div class="sf-modal-row">
          <label class="sf-modal-label">Extract</label>
          <select id="sf-field-attr" class="sf-modal-select">
            <option value="text" ${guessedAttr === 'text' ? 'selected' : ''}>Inner text</option>
            <option value="href" ${guessedAttr === 'href' ? 'selected' : ''}>href (link URL)</option>
            <option value="src" ${guessedAttr === 'src' ? 'selected' : ''}>src (image URL)</option>
            <option value="data-src">data-src (lazy image)</option>
            <option value="html">Inner HTML</option>
            <option value="custom">Custom attribute…</option>
          </select>
          <input id="sf-custom-attr" class="sf-modal-input" placeholder="e.g. data-price" style="margin-top:6px;display:none;" />
        </div>

        <div class="sf-modal-row sf-toggle-row">
          <label>
            <input type="checkbox" id="sf-multiple" ${isMultiple ? 'checked' : ''} />
            Join all matches with ";" <span style="color:#64748b">(for multiple images, tags etc.)</span>
          </label>
        </div>

        <div class="sf-modal-row">
          <div class="sf-selector-preview">${escHtml(selector)}</div>
        </div>

        <div class="sf-modal-actions">
          <button class="sf-btn-primary" id="sf-modal-save">Save Field</button>
          ${count > 1 ? `<button class="sf-btn-secondary" id="sf-set-listing">Set as Listing Selector →</button>` : ''}
          <button class="sf-btn-cancel" id="sf-modal-cancel">Cancel</button>
        </div>
      </div>
    `;
    document.body.appendChild(modalOverlay);

    document.getElementById('sf-field-attr').addEventListener('change', function () {
      document.getElementById('sf-custom-attr').style.display = this.value === 'custom' ? 'block' : 'none';
    });
    document.getElementById('sf-modal-save').addEventListener('click', saveField);
    document.getElementById('sf-set-listing')?.addEventListener('click', () => {
      closeModal();
      openListingModal({ selector, attribute: 'href', prefix: location.origin, scroll: false, nextPage: null });
    });
    document.getElementById('sf-modal-cancel').addEventListener('click', closeModal);
    modalOverlay.addEventListener('click', e => { if (e.target === modalOverlay) closeModal(); });
    setTimeout(() => document.getElementById('sf-field-name')?.focus(), 50);
  }

  function saveField() {
    const nameInput = document.getElementById('sf-field-name');
    const attrSel = document.getElementById('sf-field-attr');
    const customAttr = document.getElementById('sf-custom-attr');
    const multipleChk = document.getElementById('sf-multiple');

    const fieldName = nameInput.value.trim().replace(/\s+/g, '_');
    if (!fieldName) { nameInput.style.border = '1px solid #ef4444'; return; }

    let attribute = attrSel.value;
    if (attribute === 'custom') {
      attribute = customAttr.value.trim();
      if (!attribute) { customAttr.style.border = '1px solid #ef4444'; return; }
    }

    const field = { field: fieldName, selector: pendingSelector, attribute, multiple: multipleChk.checked, strip: true };
    const existing = fields.findIndex(f => f.field === fieldName);
    if (existing >= 0) fields[existing] = field;
    else fields.push(field);

    // Mark matched elements as tagged
    getAllMatches(pendingSelector).forEach(el => {
      el.classList.add('sf-tagged');
      el.classList.remove('sf-hover', 'sf-hover-all');
    });

    saveToStorage();
    renderPanel();
    closeModal();
  }

  // ── Listing Selector Modal (Auto-Harvest Config) ──────────────────────────
  function openListingModal(existing) {
    if (modalOverlay) modalOverlay.remove();

    const sel = existing?.selector || '';
    const scroll = existing?.scroll || false;
    const nextPage = existing?.nextPage || '';
    const matchCount = sel ? countMatches(sel) : 0;

    modalOverlay = document.createElement('div');
    modalOverlay.id = 'sf-modal-overlay';
    modalOverlay.innerHTML = `
      <div id="sf-modal">
        <h3>⚙ Auto-Harvest Configuration</h3>
        <p style="color:#64748b;font-size:11px;margin-bottom:12px;">
          Configure how ScrapeForge crawls this listing page automatically.
        </p>

        <div class="sf-modal-row">
          <label class="sf-modal-label">Item link selector <span style="color:#22c55e">(${matchCount} matches)</span></label>
          <input id="sf-listing-selector" class="sf-modal-input" value="${escHtml(sel)}" placeholder="CSS selector for each item link" />
        </div>

        <div class="sf-modal-row">
          <label class="sf-modal-label">Link URL prefix (for relative URLs)</label>
          <input id="sf-listing-prefix" class="sf-modal-input" value="${escHtml(existing?.prefix || location.origin)}" />
        </div>

        <div class="sf-modal-row">
          <label class="sf-modal-label">Pagination — Next page button selector <span style="color:#64748b">(leave blank if scroll-only)</span></label>
          <input id="sf-next-page" class="sf-modal-input" value="${escHtml(nextPage)}" placeholder="e.g. a[aria-label='Next page']" />
        </div>

        <div class="sf-modal-row sf-toggle-row">
          <label>
            <input type="checkbox" id="sf-scroll-trigger" ${scroll ? 'checked' : ''} />
            Enable infinite scroll (auto-scroll to last item to load more)
          </label>
        </div>

        <div class="sf-modal-row">
          <label class="sf-modal-label">Scroll target selector <span style="color:#64748b">(last item in list)</span></label>
          <input id="sf-scroll-target" class="sf-modal-input" value="${escHtml(existing?.scrollTarget || '')}" placeholder="e.g. div.item-card:last-of-type" />
        </div>

        <div class="sf-modal-actions">
          <button class="sf-btn-primary" id="sf-listing-save">Save Auto-Harvest Config</button>
          <button class="sf-btn-cancel" id="sf-listing-cancel">Cancel</button>
        </div>
      </div>
    `;
    document.body.appendChild(modalOverlay);

    // Live match count as user types selector
    document.getElementById('sf-listing-selector').addEventListener('input', function () {
      const count = countMatches(this.value);
      const label = this.closest('.sf-modal-row').querySelector('.sf-modal-label');
      label.innerHTML = `Item link selector <span style="color:${count > 0 ? '#22c55e' : '#ef4444'}">(${count} matches)</span>`;
      if (count > 0) highlightAll(this.value, 'sf-hover-all');
      else clearHighlight('sf-hover-all');
    });

    document.getElementById('sf-listing-save').addEventListener('click', saveListing);
    document.getElementById('sf-listing-cancel').addEventListener('click', closeModal);
    modalOverlay.addEventListener('click', e => { if (e.target === modalOverlay) closeModal(); });
  }

  function saveListing() {
    const selector = document.getElementById('sf-listing-selector').value.trim();
    const prefix = document.getElementById('sf-listing-prefix').value.trim();
    const nextPage = document.getElementById('sf-next-page').value.trim();
    const scroll = document.getElementById('sf-scroll-trigger').checked;
    const scrollTarget = document.getElementById('sf-scroll-target').value.trim();

    if (!selector) {
      document.getElementById('sf-listing-selector').style.border = '1px solid #ef4444';
      return;
    }

    listingConfig = { selector, attribute: 'href', prefix, nextPage: nextPage || null, scroll, scrollTarget: scrollTarget || null };
    clearHighlight('sf-hover-all');
    chrome.storage.local.set({ [listingKey]: listingConfig });
    renderPanel();
    closeModal();
  }

  function closeModal() {
    if (modalOverlay) { modalOverlay.remove(); modalOverlay = null; }
  }

  // ── Helpers ───────────────────────────────────────────────────────────────
  function removeField(idx) {
    fields.splice(idx, 1);
    saveToStorage();
    renderPanel();
  }

  function clearAll() {
    if (!confirm('Clear all tagged fields and listing config?')) return;
    fields = [];
    listingConfig = null;
    saveToStorage();
    chrome.storage.local.remove(listingKey);
    renderPanel();
    document.querySelectorAll('.sf-tagged,.sf-field-highlight').forEach(el => {
      el.classList.remove('sf-tagged', 'sf-field-highlight');
    });
  }

  function saveToStorage() {
    chrome.storage.local.set({ [domainKey]: fields });
  }

  function escHtml(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  // ── Export ────────────────────────────────────────────────────────────────
  function exportConfig() {
    const listing = listingConfig
      ? {
        item_link_selector: listingConfig.selector,
        item_link_attribute: 'href',
        item_link_prefix: listingConfig.prefix || location.origin,
        next_page_selector: listingConfig.nextPage || null,
        next_page_attribute: 'href',
        scroll_trigger: listingConfig.scroll || false,
        scroll_target_selector: listingConfig.scrollTarget || null,
        max_pages: 500,
        scroll_max_pages: 500,
      }
      : {
        // User hasn't configured a listing selector yet — empty string
        // will fail schema validation so they know to fill it in.
        item_link_selector: '',
        item_link_attribute: 'href',
        item_link_prefix: location.origin,
        next_page_selector: null,
        scroll_trigger: false,
        scroll_target_selector: null,
        max_pages: 500,
      };

    // listing_fetcher: 'dynamic' for scroll pages (need JS),
    // 'stealthy' for standard pagination.
    const listingFetcher = (listingConfig?.scroll) ? 'dynamic' : 'stealthy';

    const config = {
      site_domain: location.hostname,
      version: '1.0',
      fetcher: 'stealthy',
      listing_fetcher: listingFetcher,
      concurrency: 5,
      delay_min: 1.0,
      delay_max: 3.0,
      max_retries: 3,
      listing,
      detail: fields.map(f => ({
        field: f.field,
        selector: f.selector,
        attribute: f.attribute,
        multiple: f.multiple,
        ...(f.multiple ? { separator: ';' } : {}),
        strip: true,
      })),
    };

    const blob = new Blob([JSON.stringify(config, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `scrapeforge_${location.hostname.replace(/\./g, '_')}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  // ── Init ──────────────────────────────────────────────────────────────────
  function init() {
    if (document.getElementById('sf-panel')) {
      panelEl = document.getElementById('sf-panel');
      panelEl.classList.toggle('sf-panel-open');
      return;
    }
    createTooltip();
    createPanel();
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg.action === 'toggle_panel') init();
    if (msg.action === 'clear_all') {
      // Called from popup.js Clear button — reset state without page reload
      fields = [];
      listingConfig = null;
      chrome.storage.local.remove(listingKey);
      if (panelEl) {
        // Update the live panel if it's already open
        renderPanel();
      }
      // Also remove visual tagging highlights from the page
      document.querySelectorAll('.sf-tagged, .sf-field-highlight').forEach(el => {
        el.classList.remove('sf-tagged', 'sf-field-highlight');
      });
    }
  });

})();
