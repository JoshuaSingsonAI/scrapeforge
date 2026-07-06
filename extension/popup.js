// popup.js — ScrapeForge extension popup logic

document.addEventListener('DOMContentLoaded', () => {
    // ── Show current tab domain ───────────────────────────────────────────────
    chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
        const tab = tabs[0];
        if (!tab || !tab.url) return;

        try {
            const domain = new URL(tab.url).hostname;
            document.getElementById('domain-label').textContent = domain;

            // Load saved fields count for this domain
            const domainKey = 'sf_fields_' + domain;
            const listingKey = 'sf_listing_' + domain;
            chrome.storage.local.get([domainKey, listingKey], (res) => {
                const fields = res[domainKey] || [];
                const listing = res[listingKey] || null;

                const fieldsBadge = document.getElementById('fields-count');
                if (fieldsBadge) {
                    if (fields.length > 0 || listing) {
                        fieldsBadge.textContent =
                            `${fields.length} field${fields.length !== 1 ? 's' : ''}` +
                            (listing ? ' · listing ✓' : '');
                        fieldsBadge.style.color = '#22c55e';
                    } else {
                        fieldsBadge.textContent = 'No fields tagged yet';
                        fieldsBadge.style.color = '#475569';
                    }
                }
            });
        } catch {
            document.getElementById('domain-label').textContent = 'Unknown page';
        }
    });

    // ── Open inspector panel ──────────────────────────────────────────────────
    // NOTE: content.js is already injected by manifest content_scripts on
    // document_idle. We must NOT re-inject it via executeScript or the IIFE
    // will run a second time (panel duplicated, state reset).
    // Instead, just send the toggle message — the already-running script handles it.
    document.getElementById('open-panel-btn').addEventListener('click', () => {
        chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
            const tab = tabs[0];
            if (!tab) return;

            // Send toggle message to the already-running content script.
            // Fallback: if message fails (e.g. extension-page, chrome://) do nothing.
            chrome.tabs.sendMessage(tab.id, { action: 'toggle_panel' }, () => {
                if (chrome.runtime.lastError) {
                    // Content script not running on this page (e.g. chrome:// URL)
                    return;
                }
            });

            // Close popup after a tick so the message has time to dispatch.
            setTimeout(() => window.close(), 80);
        });
    });

    // ── Clear all fields for this domain ─────────────────────────────────────
    document.getElementById('clear-btn')?.addEventListener('click', () => {
        chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
            const tab = tabs[0];
            if (!tab || !tab.url) return;

            try {
                const domain = new URL(tab.url).hostname;
                const domainKey = 'sf_fields_' + domain;
                const listingKey = 'sf_listing_' + domain;

                if (!confirm(`Clear all tagged fields for ${domain}?`)) return;

                chrome.storage.local.remove([domainKey, listingKey], () => {
                    // Notify the content script panel to re-render if open
                    chrome.tabs.sendMessage(tab.id, { action: 'clear_all' }, () => {
                        void chrome.runtime.lastError; // suppress error if panel not open
                    });
                    document.getElementById('fields-count').textContent = 'No fields tagged yet';
                    document.getElementById('fields-count').style.color = '#475569';
                });
            } catch {
                // ignore
            }
        });
    });
});
