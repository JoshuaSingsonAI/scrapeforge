// background.js — ScrapeForge service worker (Manifest V3)
// Minimal — all logic lives in content.js

chrome.runtime.onInstalled.addListener(() => {
    console.log('ScrapeForge installed.');
});
