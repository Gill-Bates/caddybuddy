//
// app/static/js/maintenance-editor.js
// Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
// SPDX-License-Identifier: MPL-2.0
//

// Progressive WYSIWYG editor for the maintenance page; the raw textarea works without JS,
// and the server sanitizes the submitted HTML, so the editor only handles formatting.

(() => {
    "use strict";

    const SAFE_LINK_PATTERN = /^(https?:\/\/|mailto:)/i;
    const BLOCK_TAGS = new Set(["h1", "h2", "p"]);

    const currentBlockTag = (content) => {
        const selection = document.getSelection();
        let node = selection && selection.rangeCount ? selection.anchorNode : null;
        while (node && node !== content) {
            const tag = node.nodeName.toLowerCase();
            if (BLOCK_TAGS.has(tag)) {
                return tag;
            }
            node = node.parentNode;
        }
        return null;
    };

    const selectionInside = (content) => {
        const selection = document.getSelection();
        return Boolean(selection && selection.rangeCount && content.contains(selection.anchorNode));
    };

    const initialize = () => {
        const form = document.querySelector("[data-maintenance-editor]");
        if (!form) {
            return;
        }
        const toolbar = form.querySelector("[data-maintenance-editor-toolbar]");
        const content = form.querySelector("[data-maintenance-editor-content]");
        const source = form.querySelector("[data-maintenance-editor-source]");
        const label = form.querySelector("#maintenance-page-label");
        if (!toolbar || !content || !source) {
            return;
        }

        content.innerHTML = source.value;
        source.hidden = true;
        source.required = false;
        toolbar.hidden = false;
        content.hidden = false;
        document.execCommand("defaultParagraphSeparator", false, "p");

        const updateToolState = () => {
            if (!selectionInside(content)) {
                return;
            }
            const blockTag = currentBlockTag(content);
            toolbar.querySelectorAll("[data-editor-command]").forEach((button) => {
                let active = false;
                try {
                    active = document.queryCommandState(button.dataset.editorCommand);
                } catch {
                    // Unsupported command: leave the button unpressed.
                }
                button.setAttribute("aria-pressed", String(active));
            });
            toolbar.querySelectorAll("[data-editor-block]").forEach((button) => {
                button.setAttribute("aria-pressed", String(button.dataset.editorBlock === blockTag));
            });
        };

        const run = (command, value = null) => {
            content.focus();
            document.execCommand(command, false, value);
            updateToolState();
        };

        // Keep the text selection when a toolbar button is clicked with the mouse.
        toolbar.addEventListener("mousedown", (event) => {
            if (event.target.closest("button")) {
                event.preventDefault();
            }
        });

        const insertLink = async (trigger) => {
            const selection = document.getSelection();
            const savedRange = selectionInside(content) ? selection.getRangeAt(0).cloneRange() : null;
            const app = window.CaddyBuddyApp;
            if (typeof app?.confirmAction !== "function") {
                return;
            }
            const result = await app.confirmAction({
                title: "Insert link",
                message: "Enter the address the selected text should link to.",
                accept: "Insert link",
                returnFocus: trigger,
                input: {
                    label: "Link URL",
                    type: "text",
                    value: "https://",
                    inputMode: "url",
                    validate: (value) => (SAFE_LINK_PATTERN.test(value.trim())
                        ? ""
                        : "Links must start with https://, http:// or mailto:."),
                },
            });
            if (!result.confirmed) {
                trigger.focus();
                return;
            }
            content.focus();
            if (savedRange) {
                selection.removeAllRanges();
                selection.addRange(savedRange);
            }
            run("createLink", result.value.trim());
        };

        toolbar.addEventListener("click", (event) => {
            const button = event.target.closest("button");
            if (!button) {
                return;
            }
            if (button.dataset.editorCommand) {
                run(button.dataset.editorCommand);
            } else if (button.dataset.editorBlock) {
                run("formatBlock", `<${button.dataset.editorBlock}>`);
            } else if (button.hasAttribute("data-editor-link")) {
                void insertLink(button);
            }
        });

        if (label) {
            label.addEventListener("click", (event) => {
                event.preventDefault();
                content.focus();
            });
        }

        document.addEventListener("selectionchange", updateToolState);

        // Copies the editor into the textarea; an empty page is rejected here because
        // the server would refuse it and a Save redirect would drop the draft.
        const syncSource = () => {
            if (!content.textContent.trim()) {
                content.setAttribute("aria-invalid", "true");
                content.focus();
                window.CaddyBuddyApp?.pushInlineFlash?.("danger", "The maintenance page must not be empty.");
                return false;
            }
            content.removeAttribute("aria-invalid");
            source.value = content.innerHTML.trim();
            return true;
        };

        const previewButton = form.querySelector("[data-maintenance-preview-button]");
        const previewForm = document.querySelector("[data-maintenance-preview-form]");
        const previewInput = previewForm?.querySelector("[data-maintenance-preview-input]");
        const previewModal = document.getElementById("maintenancePagePreviewModal");

        if (previewButton && previewForm && previewInput && previewModal) {
            previewButton.addEventListener("click", () => {
                if (!syncSource()) {
                    return;
                }
                previewInput.value = source.value;
                previewForm.requestSubmit();
                window.bootstrap.Modal.getOrCreateInstance(previewModal).show();
            });
        }

        // Capture phase: runs before the shared loading-submit handler, which skips
        // prevented submits, so the Save button is not left in its busy state.
        form.addEventListener("submit", (event) => {
            if (!syncSource()) {
                event.preventDefault();
            }
        }, { capture: true });
    };

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initialize, { once: true });
    } else {
        initialize();
    }
})();
