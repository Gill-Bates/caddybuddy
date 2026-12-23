//
// app/static/js/app-core.js
// Copyright (C) 2026 Gill-Bates http://github.com/Gill-Bates
// SPDX-License-Identifier: MPL-2.0
//

(() => {
    "use strict";

    const App = window.CaddyBuddyApp || (window.CaddyBuddyApp = {});

    App.allowedConfirmButtonClasses = new Set([
        "btn-primary",
        "btn-secondary",
        "btn-danger",
        "btn-warning",
    ]);

    App.allowedFlashCategories = new Set([
        "success",
        "danger",
        "warning",
        "info",
        "primary",
        "secondary",
    ]);

    App.readCsrfToken = (form = null) => {
        if (form instanceof HTMLFormElement) {
            const tokenInput = form.elements.namedItem("csrf_token");
            if (tokenInput instanceof HTMLInputElement && typeof tokenInput.value === "string") {
                return tokenInput.value;
            }

            const markedToken = form.querySelector("[data-csrf-token]");
            if (markedToken instanceof HTMLInputElement && typeof markedToken.value === "string") {
                return markedToken.value;
            }
        }

        const metaToken = document.querySelector("meta[name='csrf-token']");
        if (metaToken instanceof HTMLMetaElement && metaToken.content) {
            return metaToken.content;
        }

        return document.body?.dataset.csrfToken || "";
    };

    App.markInitialized = (element, datasetKey) => {
        if (!(element instanceof HTMLElement)) {
            return false;
        }
        if (element.dataset[datasetKey] === "true") {
            return false;
        }
        element.dataset[datasetKey] = "true";
        return true;
    };

    // Mirrors Python str.isalnum() in app/services/auth.py: letters and numbers are not special.
    App.hasSpecialCharacter = (value) => /[^\p{L}\p{N}]/u.test(value);
    App.resolveSameOriginUrl = (rawUrl) => {
        const url = new URL(rawUrl, window.location.origin);
        if (url.origin !== window.location.origin) {
            throw new Error("External URLs are not allowed.");
        }
        return url.toString();
    };

    App.serializeComparableFormState = (form) => {
        if (!(form instanceof HTMLFormElement)) {
            return "";
        }

        const formData = new FormData(form);
        const entries = [];
        for (const [key, value] of formData.entries()) {
            if (key === "csrf_token" || value instanceof File) {
                continue;
            }
            entries.push([key, String(value)]);
        }

        entries.sort(([leftKey, leftValue], [rightKey, rightValue]) => {
            if (leftKey === rightKey) {
                return leftValue.localeCompare(rightValue);
            }
            return leftKey.localeCompare(rightKey);
        });
        return JSON.stringify(entries);
    };

    App.hasUnsavedManagedFormChanges = () => {
        for (const form of document.querySelectorAll("form[data-site-config-form]")) {
            if (!(form instanceof HTMLFormElement)) {
                continue;
            }

            const initialState = form.dataset.initialSerializedState;
            if (typeof initialState === "string" && initialState !== "" && App.serializeComparableFormState(form) !== initialState) {
                return true;
            }
        }

        for (const form of document.querySelectorAll("form[data-caddyfile-config-form]")) {
            if (!(form instanceof HTMLFormElement)) {
                continue;
            }

            const caddyfileInput = form.elements.namedItem("caddyfile");
            const initialState = form.dataset.initialSerializedState || "";
            if (caddyfileInput instanceof HTMLTextAreaElement && caddyfileInput.value !== initialState) {
                return true;
            }
        }

        for (const form of document.querySelectorAll("form[data-auto-save-form]")) {
            if (!(form instanceof HTMLFormElement)) {
                continue;
            }

            const initialState = form.dataset.lastSavedSerializedState
                || form.dataset.initialSerializedState
                || "";
            if (initialState !== "" && App.serializeComparableFormState(form) !== initialState) {
                return true;
            }
        }

        return false;
    };

    const sseEventListeners = new Set();

    App.addSseEventListener = (listener) => {
        if (typeof listener === "function") {
            sseEventListeners.add(listener);
        }
    };

    App.removeSseEventListener = (listener) => {
        sseEventListeners.delete(listener);
    };

    App.initializeLiveUpdates = () => {
        const body = document.body;
        if (!(body instanceof HTMLElement) || body.dataset.liveUpdatesEnabled === "false") {
            return;
        }

        const relevantResources = {
            "/caddyfile": ["caddyfile"],
            "/sites": ["site"],
            "/ssl-labs": ["ssllabs_scan"],
        };

        const currentPath = window.location.pathname;
        const segments = currentPath.split("/").filter(Boolean);
        const activeBaseSegment = segments.length > 0 ? `/${segments[0]}` : "/";
        const relevantTypes = new Set(relevantResources[activeBaseSegment] || []);
        // Allow SSE connection even if no reload types, for real-time UI updates (e.g., certificates)
        const hasRelevantTypes = relevantTypes.size > 0;
        if (App.liveUpdatesInitializedPath === activeBaseSegment) {
            return;
        }
        if (typeof App.liveUpdatesCleanup === "function") {
            App.liveUpdatesCleanup();
        }
        App.liveUpdatesInitializedPath = activeBaseSegment;

        let eventSource = null;
        let reconnectTimeoutId = null;
        let reloadTimeoutId = null;
        let reconnectAttempts = 0;
        const MAX_RECONNECT_ATTEMPTS = 5;
        let reloadPendingWhileHidden = false;
        let unsavedReloadNoticeShown = false;

        const clearReconnectTimeout = () => {
            if (reconnectTimeoutId !== null) {
                window.clearTimeout(reconnectTimeoutId);
                reconnectTimeoutId = null;
            }
        };

        const clearReloadTimeout = () => {
            if (reloadTimeoutId !== null) {
                window.clearTimeout(reloadTimeoutId);
                reloadTimeoutId = null;
            }
        };

        const scheduleReconnect = () => {
            if (document.hidden || reconnectTimeoutId !== null || reconnectAttempts >= MAX_RECONNECT_ATTEMPTS) {
                return;
            }

            reconnectAttempts += 1;
            const delay = Math.min(1000 * Math.pow(2, reconnectAttempts - 1), 30000);
            reconnectTimeoutId = window.setTimeout(() => {
                reconnectTimeoutId = null;
                connect();
            }, delay);
        };

        const triggerReload = () => {
            if (document.hidden) {
                reloadPendingWhileHidden = true;
                clearReloadTimeout();
                return;
            }
            if (App.hasUnsavedManagedFormChanges()) {
                reloadPendingWhileHidden = true;
                clearReloadTimeout();
                if (!unsavedReloadNoticeShown) {
                    App.pushInlineFlash?.("info", "External changes detected. Refresh after saving your current edits.");
                    unsavedReloadNoticeShown = true;
                }
                return;
            }
            if (reloadTimeoutId !== null) {
                return;
            }

            reloadTimeoutId = window.setTimeout(() => {
                reloadTimeoutId = null;
                reloadPendingWhileHidden = false;
                unsavedReloadNoticeShown = false;
                window.location.reload();
            }, 250);
        };

        const disconnect = () => {
            if (eventSource !== null) {
                eventSource.close();
                eventSource = null;
            }
            clearReconnectTimeout();
        };

        const connect = () => {
            if (document.hidden || eventSource !== null) {
                return;
            }

            try {
                eventSource = new EventSource(App.resolveSameOriginUrl("/api/v1/events"));
            } catch (error) {
                console.error("Could not initialize live updates:", error);
                scheduleReconnect();
                return;
            }
            eventSource.onopen = () => {
                reconnectAttempts = 0;
                clearReconnectTimeout();
            };

            const handleResourceEvent = (event) => {
                for (const listener of sseEventListeners) {
                    try {
                        listener(event);
                    } catch (error) {
                        console.error("SSE event listener failed:", error);
                    }
                }

                try {
                    const payload = JSON.parse(event.data);
                    if (hasRelevantTypes && relevantTypes.has(payload.type)) {
                        triggerReload();
                    }
                } catch {
                    // Ignore malformed event payloads.
                }
            };

            eventSource.onmessage = handleResourceEvent;
            eventSource.addEventListener("resource", handleResourceEvent);

            eventSource.onerror = () => {
                disconnect();
                scheduleReconnect();
            };
        };

        const handleVisibilityChange = () => {
            if (document.hidden) {
                if (reloadTimeoutId !== null) {
                    reloadPendingWhileHidden = true;
                    clearReloadTimeout();
                }
                disconnect();
                return;
            }
            if (reloadPendingWhileHidden) {
                triggerReload();
                return;
            }
            connect();
        };

        const handleBeforeUnload = () => {
            clearReloadTimeout();
            disconnect();
        };

        document.addEventListener("visibilitychange", handleVisibilityChange);
        window.addEventListener("beforeunload", handleBeforeUnload);

        App.liveUpdatesCleanup = () => {
            document.removeEventListener("visibilitychange", handleVisibilityChange);
            window.removeEventListener("beforeunload", handleBeforeUnload);
            clearReloadTimeout();
            disconnect();
            if (App.liveUpdatesCleanup) {
                App.liveUpdatesCleanup = null;
            }
            if (App.liveUpdatesInitializedPath === activeBaseSegment) {
                App.liveUpdatesInitializedPath = null;
            }
        };

        connect();
    };

    App.initializeMobileMenu = () => {
        const toggle = document.getElementById("mobileMenuToggle");
        const sidebar = document.getElementById("appSidebar");
        const backdrop = document.getElementById("sidebarBackdrop");
        const appContent = document.querySelector(".app-content");
        if (
            !(toggle instanceof HTMLButtonElement) ||
            !(sidebar instanceof HTMLElement) ||
            !(backdrop instanceof HTMLElement)
        ) {
            return;
        }

        const getFocusableSidebarElements = () => Array.from(
            sidebar.querySelectorAll("a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])")
        ).filter((element) => element instanceof HTMLElement && element.getClientRects().length > 0);

        // The toggle sits outside the sidebar but is the visible close control, so Tab cycles through it too.
        const getTrapElements = () => [toggle, ...getFocusableSidebarElements()];

        const setPageInert = (enabled) => {
            if (appContent instanceof HTMLElement) {
                appContent.inert = enabled;
                if (enabled) {
                    appContent.setAttribute("aria-hidden", "true");
                } else {
                    appContent.removeAttribute("aria-hidden");
                }
            }
        };

        // overflow:hidden alone does not stop background scroll on iOS Safari, so the body is
        // fixed at its offset while the menu is open and the scroll position restored on close.
        let lockedScrollY = null;
        const lockPageScroll = () => {
            if (lockedScrollY !== null) {
                return;
            }
            lockedScrollY = window.scrollY;
            document.body.style.position = "fixed";
            document.body.style.top = `-${lockedScrollY}px`;
            document.body.style.width = "100%";
        };
        const unlockPageScroll = () => {
            if (lockedScrollY === null) {
                return;
            }
            const scrollY = lockedScrollY;
            lockedScrollY = null;
            document.body.style.removeProperty("position");
            document.body.style.removeProperty("top");
            document.body.style.removeProperty("width");
            window.scrollTo(0, scrollY);
        };
        const closeMenu = (restoreFocus = false) => {
            sidebar.classList.remove("is-open");
            backdrop.classList.remove("is-visible");
            backdrop.setAttribute("aria-hidden", "true");
            toggle.classList.remove("is-active");
            toggle.setAttribute("aria-expanded", "false");
            toggle.setAttribute("aria-label", "Open menu");
            document.body.classList.remove("app-body--menu-open");
            unlockPageScroll();
            setPageInert(false);
            if (restoreFocus) {
                toggle.focus({ preventScroll: true });
            }
        };

        const openMenu = () => {
            sidebar.classList.add("is-open");
            backdrop.classList.add("is-visible");
            backdrop.setAttribute("aria-hidden", "false");
            toggle.classList.add("is-active");
            toggle.setAttribute("aria-expanded", "true");
            toggle.setAttribute("aria-label", "Close menu");
            lockPageScroll();
            document.body.classList.add("app-body--menu-open");
            setPageInert(true);

            const firstFocusable = getFocusableSidebarElements()[0];
            if (firstFocusable instanceof HTMLElement) {
                firstFocusable.focus({ preventScroll: true });
            }
        };

        if (typeof toggle.mobileMenuCleanup === "function") {
            toggle.mobileMenuCleanup();
        }
        if (!App.markInitialized(toggle, "mobileMenuInitialized")) {
            return;
        }

        const handleToggleClick = () => {
            if (sidebar.classList.contains("is-open")) {
                closeMenu();
            } else {
                openMenu();
            }
        };

        const handleBackdropClick = () => closeMenu(true);

        const handleSidebarClick = (event) => {
            if (!(event.target instanceof HTMLElement)) {
                return;
            }
            if (event.target.closest("a.app-nav__link, button[type='submit']") !== null) {
                closeMenu();
            }
        };

        const handleKeydown = (event) => {
            if (!sidebar.classList.contains("is-open")) {
                return;
            }

            if (event.key === "Escape") {
                closeMenu(true);
                return;
            }

            if (event.key !== "Tab") {
                return;
            }

            const focusable = getTrapElements();
            const first = focusable[0];
            const last = focusable.at(-1);
            if (!(first instanceof HTMLElement) || !(last instanceof HTMLElement)) {
                return;
            }

            if (!focusable.includes(document.activeElement)) {
                event.preventDefault();
                first.focus({ preventScroll: true });
                return;
            }

            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last.focus({ preventScroll: true });
            } else if (!event.shiftKey && document.activeElement === first && focusable.length > 1) {
                // The brand link sits between the toggle and the sidebar in DOM order but is outside the trap.
                event.preventDefault();
                focusable[1].focus({ preventScroll: true });
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first.focus({ preventScroll: true });
            }
        };

        const desktopMediaQuery = window.matchMedia("(min-width: 992px)");
        const handleDesktopChange = (event) => {
            if (event.matches) {
                closeMenu();
            }
        };

        const cleanupMobileMenu = () => {
            toggle.removeEventListener("click", handleToggleClick);
            backdrop.removeEventListener("click", handleBackdropClick);
            sidebar.removeEventListener("click", handleSidebarClick);
            document.removeEventListener("keydown", handleKeydown);
            if (typeof desktopMediaQuery.removeEventListener === "function") {
                desktopMediaQuery.removeEventListener("change", handleDesktopChange);
            } else if (typeof desktopMediaQuery.removeListener === "function") {
                desktopMediaQuery.removeListener(handleDesktopChange);
            }
            window.removeEventListener("beforeunload", cleanupMobileMenu);
            unlockPageScroll();
            delete toggle.dataset.mobileMenuInitialized;
            if (toggle.mobileMenuCleanup === cleanupMobileMenu) {
                toggle.mobileMenuCleanup = null;
            }
        };

        toggle.mobileMenuCleanup = cleanupMobileMenu;

        toggle.addEventListener("click", handleToggleClick);
        backdrop.addEventListener("click", handleBackdropClick);
        sidebar.addEventListener("click", handleSidebarClick);
        document.addEventListener("keydown", handleKeydown);

        if (typeof desktopMediaQuery.addEventListener === "function") {
            desktopMediaQuery.addEventListener("change", handleDesktopChange);
        } else if (typeof desktopMediaQuery.addListener === "function") {
            desktopMediaQuery.addListener(handleDesktopChange);
        }

        window.addEventListener("beforeunload", cleanupMobileMenu, { once: true });
    };

    App.initializeResponsiveCodeTextareas = () => {
        window.CaddyBuddyCodeMirror?.initialize?.();
    };

    // Bootstrap tabs don't restore themselves from the URL, so any reload falls
    // back to the first tab. Mirror the active tab in the hash to restore it.
    App.initializeSettingsTabs = () => {
        const tabList = document.getElementById("settingsTabs");
        if (!App.markInitialized(tabList, "settingsTabsInitialized")) {
            return;
        }

        const triggers = Array.from(tabList.querySelectorAll("[data-bs-toggle='tab']"));

        const activateFromHash = () => {
            const target = triggers.find((trigger) => trigger.getAttribute("data-bs-target") === window.location.hash);
            if (target instanceof HTMLElement && window.bootstrap?.Tab) {
                window.bootstrap.Tab.getOrCreateInstance(target).show();
            }
        };

        activateFromHash();

        for (const trigger of triggers) {
            trigger.addEventListener("shown.bs.tab", (event) => {
                const targetSelector = event.target instanceof HTMLElement
                    ? event.target.getAttribute("data-bs-target")
                    : null;
                if (targetSelector) {
                    history.replaceState(null, "", targetSelector);
                }
            });
        }
    };

    App.initializeLoadingSubmitForms = () => {
        for (const form of document.querySelectorAll("form[data-loading-submit-form]")) {
            if (!(form instanceof HTMLFormElement) || form.dataset.loadingSubmitInitialized === "true") {
                continue;
            }
            form.dataset.loadingSubmitInitialized = "true";

            form.addEventListener("submit", (event) => {
                if (event.defaultPrevented) {
                    return;
                }

                if (form.hasAttribute("data-require-csrf") && !App.readCsrfToken(form)) {
                    event.preventDefault();
                    App.pushInlineFlash?.("danger", "Security token is missing. Reload the page and try again.");
                    return;
                }

                const submitter = event.submitter;
                if (!(submitter instanceof HTMLElement)) {
                    return;
                }

                const button = submitter.matches("[data-loading-submit-button]")
                    ? submitter
                    : submitter.closest("[data-loading-submit-button]");
                if (!(button instanceof HTMLElement) || ("disabled" in button && button.disabled)) {
                    return;
                }

                const spinner = button.querySelector("[data-loading-submit-spinner]");
                const label = button.querySelector("[data-loading-submit-label]");
                const loadingText = button.dataset.loadingLabel || button.textContent?.trim() || "Processing...";

                if ("disabled" in button) {
                    button.disabled = true;
                }
                button.setAttribute("aria-disabled", "true");
                button.setAttribute("aria-busy", "true");

                if (spinner instanceof HTMLElement) {
                    spinner.classList.remove("d-none");
                }
                if (label instanceof HTMLElement) {
                    label.textContent = loadingText;
                } else if (button instanceof HTMLInputElement && button.type === "submit") {
                    button.value = loadingText;
                }
            });
        }
    };

    // Time a paused toast still gets after the pointer or focus leaves it.
    const TOAST_RESUME_GRACE_MS = 1500;
    // Upper bound for the slide-out (--cb-duration-slide plus headroom).
    const TOAST_SLIDE_FALLBACK_MS = 400;
    // Extra travel past the viewport edge so the toast's box shadow is not left behind.
    const TOAST_EXIT_MARGIN_PX = 12;

    // The exit distance (--cb-toast-exit-x/-y) depends on the stack layout, so CSS cannot know it;
    // offsetLeft/Top is used because the slide transform does not affect it.
    App.setToastExitOffset = (toastElement) => {
        const toastStack = toastElement.offsetParent;
        if (!(toastStack instanceof HTMLElement)) {
            return;
        }
        const stackRect = toastStack.getBoundingClientRect();
        const left = stackRect.left + toastElement.offsetLeft;
        const top = stackRect.top + toastElement.offsetTop;
        toastElement.style.setProperty("--cb-toast-exit-x", `${Math.ceil(window.innerWidth - left + TOAST_EXIT_MARGIN_PX)}px`);
        toastElement.style.setProperty("--cb-toast-exit-y", `${Math.ceil(window.innerHeight - top + TOAST_EXIT_MARGIN_PX)}px`);
    };

    App.initializeAutoDismissToasts = () => {
        for (const toastElement of document.querySelectorAll("[data-auto-dismiss-toast]")) {
            if (!(toastElement instanceof HTMLElement) || toastElement.dataset.autoDismissInitialized === "true") {
                continue;
            }
            toastElement.dataset.autoDismissInitialized = "true";
            toastElement.classList.add("toast-slide");

            const delayValue = Number.parseInt(toastElement.dataset.autoDismissDelay || "5000", 10);
            const delay = Number.isFinite(delayValue) && delayValue > 0
                ? Math.min(delayValue, 60000)
                : 5000;

            // Bootstrap's Toast plugin is avoided: its autohide cannot pause, and its
            // .showing class (opacity:0 during show and hide) swallows the slide.
            let leaving = false;
            const leave = () => {
                if (leaving) {
                    return;
                }
                leaving = true;
                clearTimer();
                // prefers-reduced-motion turns the slide off (app.css), so there is
                // no transitionend to wait for and the toast goes right away.
                if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
                    toastElement.remove();
                    return;
                }
                toastElement.addEventListener("transitionend", (event) => {
                    // Ignore transitions bubbling up from the close button.
                    if (event.target === toastElement && event.propertyName === "transform") {
                        toastElement.remove();
                    }
                });
                // transitionend does not fire in a hidden tab, so remove the
                // element after the slide anyway.
                window.setTimeout(() => toastElement.remove(), TOAST_SLIDE_FALLBACK_MS);
                // Toasts below may have left since this one entered.
                App.setToastExitOffset(toastElement);
                toastElement.classList.remove("is-entered");
            };

            let timerId = 0;
            let startedAt = 0;
            let remaining = delay;

            const clearTimer = () => {
                if (timerId !== 0) {
                    window.clearTimeout(timerId);
                    timerId = 0;
                }
            };
            // The countdown pauses on hover and focus so a toast does not vanish
            // while someone reads it or reaches for the close button.
            const resumeTimer = () => {
                if (leaving) {
                    return;
                }
                clearTimer();
                startedAt = Date.now();
                timerId = window.setTimeout(() => {
                    timerId = 0;
                    leave();
                }, remaining);
            };
            const pauseTimer = () => {
                if (timerId === 0) {
                    return;
                }
                clearTimer();
                // Always leave a grace period so the toast does not disappear
                // the instant the pointer or focus leaves it.
                remaining = Math.max(TOAST_RESUME_GRACE_MS, remaining - (Date.now() - startedAt));
            };

            for (const eventName of ["mouseenter", "focusin"]) {
                toastElement.addEventListener(eventName, pauseTimer);
            }
            for (const eventName of ["mouseleave", "focusout"]) {
                toastElement.addEventListener(eventName, resumeTimer);
            }
            toastElement.querySelector("[data-toast-dismiss]")?.addEventListener("click", leave);

            toastElement.classList.add("show");
            // Jump to the exact offset instead of sliding there, and flush first so the
            // browser does not merge the start and end states and skip the slide.
            toastElement.style.transition = "none";
            App.setToastExitOffset(toastElement);
            void toastElement.offsetWidth;
            toastElement.style.removeProperty("transition");
            toastElement.classList.add("is-entered");
            resumeTimer();
        }
    };

    App.ensureToastStack = () => {
        const existing = document.querySelector(".app-toast-stack");
        if (existing instanceof HTMLElement) {
            return existing;
        }
        const appContent = document.querySelector(".app-content") || document.body;
        if (!(appContent instanceof HTMLElement)) {
            return null;
        }
        const toastStack = document.createElement("div");
        // Keep this class list in sync with templates/partials/flashes.html.
        toastStack.className = "toast-container app-toast-stack position-fixed bottom-0 end-0 p-3";
        appContent.append(toastStack);
        return toastStack;
    };

    App.pushInlineFlash = (category, message) => {
        const toastStack = App.ensureToastStack();
        if (!(toastStack instanceof HTMLElement)) {
            return;
        }

        const safeCategory = App.allowedFlashCategories.has(category) ? category : "info";
        const isAlertFlash = safeCategory === "danger" || safeCategory === "warning";

        const toastElement = document.createElement("div");
        toastElement.className = `toast toast-slide align-items-center text-bg-${safeCategory} border-0`;
        toastElement.setAttribute("role", isAlertFlash ? "alert" : "status");
        toastElement.setAttribute("aria-live", isAlertFlash ? "assertive" : "polite");
        toastElement.setAttribute("aria-atomic", "true");
        toastElement.setAttribute("data-auto-dismiss-toast", "");
        toastElement.setAttribute("data-auto-dismiss-delay", isAlertFlash ? "12000" : "5000");

        const content = document.createElement("div");
        content.className = "d-flex";

        const body = document.createElement("div");
        body.className = "toast-body";
        body.textContent = message;

        const closeButton = document.createElement("button");
        closeButton.type = "button";
        closeButton.className = "btn-close btn-close-white";
        closeButton.setAttribute("data-toast-dismiss", "");
        closeButton.setAttribute("aria-label", "Close");

        content.append(body, closeButton);
        toastElement.append(content);

        // Newest toast at the bottom of a bottom-anchored stack, matching the
        // document order of the server-rendered flashes in flashes.html.
        toastStack.append(toastElement);
        App.initializeAutoDismissToasts();
    };

    const confirmModalElement = document.getElementById("confirmActionModal");
    const confirmModalTitleElement = document.getElementById("confirmActionModalLabel");
    const confirmModalMessageElement = document.getElementById("confirmActionModalMessage");
    const confirmModalAcceptButton = document.getElementById("confirmActionModalAccept");
    const confirmModalInputWrap = document.getElementById("confirmActionModalInputWrap");
    const confirmModalInputLabel = document.getElementById("confirmActionModalInputLabel");
    const confirmModalInput = document.getElementById("confirmActionModalInput");
    const confirmModalInputError = document.getElementById("confirmActionModalInputError");
    const defaultConfirmAcceptClass = "btn btn-primary";

    let confirmActionModal = null;
    let pendingConfirmElement = null;
    let previousActiveConfirmElement = null;
    let pendingConfirmSubmit = false;
    let pendingConfirmInput = null;
    let pendingConfirmValue = "";
    let pendingConfirmResolver = null;

    const hasConfirmInput = () => confirmModalInput instanceof HTMLInputElement
        && confirmModalInputWrap instanceof HTMLElement;

    const clearConfirmInputError = () => {
        if (!hasConfirmInput()) {
            return;
        }
        confirmModalInput.setCustomValidity("");
        confirmModalInput.classList.remove("is-invalid");
        confirmModalInput.removeAttribute("aria-invalid");
        if (confirmModalInputError instanceof HTMLElement) {
            confirmModalInputError.textContent = "";
        }
    };

    const configureConfirmInput = (config) => {
        pendingConfirmInput = config;
        pendingConfirmValue = "";
        if (!hasConfirmInput()) {
            return;
        }
        clearConfirmInputError();
        confirmModalInputWrap.hidden = config === null;
        confirmModalInput.value = config?.value ?? "";
        confirmModalInput.type = config?.type || "text";
        confirmModalInput.required = config !== null && config.required !== false;
        confirmModalInput.autocomplete = config?.autocomplete || "off";
        if (config?.inputMode) {
            confirmModalInput.inputMode = config.inputMode;
        } else {
            confirmModalInput.removeAttribute("inputmode");
        }
        if (confirmModalInputLabel instanceof HTMLElement) {
            confirmModalInputLabel.textContent = config?.label || "Value";
        }
    };

    const validateConfirmInput = () => {
        if (pendingConfirmInput === null || !hasConfirmInput()) {
            return true;
        }
        const customMessage = typeof pendingConfirmInput.validate === "function"
            ? pendingConfirmInput.validate(confirmModalInput.value)
            : "";
        confirmModalInput.setCustomValidity(customMessage || "");
        if (confirmModalInput.checkValidity()) {
            clearConfirmInputError();
            return true;
        }
        confirmModalInput.classList.add("is-invalid");
        confirmModalInput.setAttribute("aria-invalid", "true");
        if (confirmModalInputError instanceof HTMLElement) {
            confirmModalInputError.textContent = confirmModalInput.validationMessage;
        }
        confirmModalInput.focus();
        return false;
    };

    const getConfirmActionModal = () => {
        if (!(confirmModalElement instanceof HTMLElement) || !window.bootstrap?.Modal) {
            return null;
        }
        if (confirmActionModal === null) {
            confirmActionModal = new window.bootstrap.Modal(confirmModalElement);
        }
        return confirmActionModal;
    };

    const resetPendingConfirm = () => {
        pendingConfirmSubmit = false;
        pendingConfirmElement = null;
        previousActiveConfirmElement = null;
        pendingConfirmResolver = null;
        configureConfirmInput(null);
        if (confirmModalTitleElement instanceof HTMLElement) {
            confirmModalTitleElement.textContent = "Confirm action";
        }
        if (confirmModalMessageElement instanceof HTMLElement) {
            confirmModalMessageElement.textContent = "Continue?";
        }
        if (confirmModalAcceptButton instanceof HTMLButtonElement) {
            confirmModalAcceptButton.disabled = false;
            confirmModalAcceptButton.textContent = "Continue";
            confirmModalAcceptButton.className = defaultConfirmAcceptClass;
        }
    };

    const isSubmitControl = (element) => {
        if (element instanceof HTMLButtonElement) {
            return element.type === "submit" || element.type === "";
        }
        if (element instanceof HTMLInputElement) {
            return element.type === "submit" || element.type === "image";
        }
        return false;
    };

    const isDisabledConfirmTarget = (element) => {
        if (!(element instanceof HTMLElement)) {
            return true;
        }
        if (element.getAttribute("aria-disabled") === "true") {
            return true;
        }
        if ("disabled" in element && element.disabled === true) {
            return true;
        }
        return element.classList.contains("disabled");
    };

    const resolveConfirmedHref = (anchor) => {
        if (!(anchor instanceof HTMLAnchorElement) || !anchor.href) {
            return null;
        }
        return App.resolveSameOriginUrl(anchor.href);
    };

    const navigateConfirmedAnchor = (anchor) => {
        const href = resolveConfirmedHref(anchor);
        if (href === null) {
            App.pushInlineFlash?.("danger", "Invalid action URL.");
            return false;
        }

        window.location.assign(href);
        return true;
    };

    const submitConfirmedElement = () => {
        const target = pendingConfirmElement;
        if (!(target instanceof HTMLElement) || isDisabledConfirmTarget(target)) {
            pendingConfirmElement = null;
            return;
        }

        if (confirmModalAcceptButton instanceof HTMLButtonElement) {
            confirmModalAcceptButton.disabled = true;
        }

        try {
            if (target instanceof HTMLAnchorElement && target.href) {
                navigateConfirmedAnchor(target);
                return;
            }

            const form = target.closest("form");
            if (!(form instanceof HTMLFormElement)) {
                return;
            }

            if (isSubmitControl(target)) {
                form.requestSubmit(target);
                return;
            }

            form.requestSubmit();
        } finally {
            pendingConfirmElement = null;
            if (confirmModalAcceptButton instanceof HTMLButtonElement) {
                confirmModalAcceptButton.disabled = false;
            }
        }
    };

    if (confirmModalElement instanceof HTMLElement) {
        confirmModalElement.addEventListener("hidden.bs.modal", () => {
            const focusTarget = previousActiveConfirmElement;
            const resolver = pendingConfirmResolver;
            if (pendingConfirmSubmit) {
                if (typeof resolver === "function") {
                    const value = pendingConfirmValue;
                    resetPendingConfirm();
                    resolver({ confirmed: true, value });
                    return;
                }
                const targetField = pendingConfirmInput?.target;
                if (targetField instanceof HTMLInputElement) {
                    targetField.value = pendingConfirmValue;
                }
                submitConfirmedElement();
                resetPendingConfirm();
                return;
            }
            resetPendingConfirm();
            if (typeof resolver === "function") {
                resolver({ confirmed: false, value: "" });
            }
            if (focusTarget instanceof HTMLElement && focusTarget.isConnected) {
                focusTarget.focus();
            }
        });
    }

    if (confirmModalElement instanceof HTMLElement) {
        confirmModalElement.addEventListener("shown.bs.modal", () => {
            if (pendingConfirmInput !== null && hasConfirmInput()) {
                confirmModalInput.focus();
            }
        });
    }

    if (hasConfirmInput()) {
        confirmModalInput.addEventListener("input", clearConfirmInputError);
        confirmModalInput.addEventListener("keydown", (event) => {
            if (event.key === "Enter") {
                event.preventDefault();
                confirmModalAcceptButton?.click();
            }
        });
    }

    if (confirmModalAcceptButton instanceof HTMLButtonElement) {
        confirmModalAcceptButton.addEventListener("click", () => {
            const modal = getConfirmActionModal();
            if (!validateConfirmInput()) {
                return;
            }
            pendingConfirmValue = pendingConfirmInput !== null && hasConfirmInput() ? confirmModalInput.value : "";
            pendingConfirmSubmit = true;
            modal?.hide();
        });
    }

    // Promise-based use of the shared modal for callers that are not a form button.
    App.confirmAction = ({ title, message, accept, btnClass, input = null, returnFocus = null } = {}) => {
        const modal = getConfirmActionModal();
        if (modal === null || pendingConfirmElement !== null || pendingConfirmResolver !== null) {
            return Promise.resolve({ confirmed: false, value: "" });
        }
        return new Promise((resolve) => {
            pendingConfirmResolver = resolve;
            previousActiveConfirmElement = returnFocus instanceof HTMLElement ? returnFocus : null;
            configureConfirmInput(input);
            if (confirmModalTitleElement instanceof HTMLElement) {
                confirmModalTitleElement.textContent = title || "Confirm action";
            }
            if (confirmModalMessageElement instanceof HTMLElement) {
                confirmModalMessageElement.textContent = message || "Continue?";
            }
            if (confirmModalAcceptButton instanceof HTMLButtonElement) {
                const safeClass = App.allowedConfirmButtonClasses.has(btnClass) ? btnClass : "btn-primary";
                confirmModalAcceptButton.className = `btn ${safeClass}`;
                confirmModalAcceptButton.textContent = accept || "Continue";
            }
            modal.show();
        });
    };

    document.addEventListener("click", (event) => {
        if (!(event.target instanceof Element)) {
            return;
        }
        const button = event.target.closest(".js-confirm");
        if (!(button instanceof HTMLElement) || isDisabledConfirmTarget(button)) {
            return;
        }

        event.preventDefault();
        event.stopPropagation();

        const ownerForm = button.closest("form");
        if (
            ownerForm instanceof HTMLFormElement
            && !ownerForm.noValidate
            && !(button instanceof HTMLButtonElement && button.formNoValidate)
            && !ownerForm.checkValidity()
        ) {
            ownerForm.reportValidity();
            return;
        }

        const modal = getConfirmActionModal();
        if (modal === null) {
            const message = button.getAttribute("data-confirm") || "Continue?";
            if (!window.confirm(message)) {
                return;
            }

            if (button instanceof HTMLAnchorElement && button.href) {
                navigateConfirmedAnchor(button);
                return;
            }
            const form = button.closest("form");
            if (form instanceof HTMLFormElement) {
                form.requestSubmit(isSubmitControl(button) ? button : undefined);
            }
            return;
        }

        pendingConfirmElement = button;
        previousActiveConfirmElement = button instanceof HTMLElement
            ? button
            : (document.activeElement instanceof HTMLElement ? document.activeElement : null);

        const inputTargetName = button.getAttribute("data-confirm-input-target");
        const inputTarget = inputTargetName && ownerForm instanceof HTMLFormElement
            ? ownerForm.elements.namedItem(inputTargetName)
            : null;
        if (inputTarget instanceof HTMLInputElement) {
            configureConfirmInput({
                target: inputTarget,
                label: button.getAttribute("data-confirm-input-label") || "Current password",
                type: button.getAttribute("data-confirm-input-type") || "password",
                autocomplete: button.getAttribute("data-confirm-input-autocomplete") || "current-password",
            });
        }

        if (confirmModalTitleElement instanceof HTMLElement) {
            confirmModalTitleElement.textContent = button.getAttribute("data-confirm-title") || button.textContent?.trim() || "Confirm action";
        }
        if (confirmModalMessageElement instanceof HTMLElement) {
            confirmModalMessageElement.textContent = button.getAttribute("data-confirm") || "Continue?";
        }
        if (confirmModalAcceptButton instanceof HTMLButtonElement) {
            const requestedButtonClass = button.getAttribute("data-confirm-btn-class") || "btn-primary";
            const confirmButtonClass = App.allowedConfirmButtonClasses.has(requestedButtonClass)
                ? requestedButtonClass
                : "btn-primary";
            confirmModalAcceptButton.className = `btn ${confirmButtonClass}`;
            confirmModalAcceptButton.textContent = button.getAttribute("data-confirm-accept") || button.textContent?.trim() || "Continue";
        }

        modal.show();
    });
})();

(() => {
    "use strict";

    const App = window.CaddyBuddyApp || (window.CaddyBuddyApp = {});

    App.initializePasswordChecklistValidation = (formSelector) => {
        const form = document.querySelector(formSelector);
        if (!(form instanceof HTMLFormElement) || form.dataset.passwordChecklistInitialized === "true") return;

        const passwordInput = form.querySelector("[data-password-checklist-password]");
        const confirmInput = form.querySelector("[data-password-checklist-confirm]");
        const submitBtn = form.querySelector("[type='submit']");
        if (!passwordInput || !confirmInput || !submitBtn) return;

        form.dataset.passwordChecklistInitialized = "true";

        const passwordLengthHint = passwordInput.getAttribute("minlength")
            || form.dataset.setupPasswordMinLength
            || "8";
        const requiredMinLength = Number.parseInt(passwordLengthHint, 10);
        const normalizedMinLength = Number.isFinite(requiredMinLength) && requiredMinLength > 0
            ? requiredMinLength
            : 8;

        const rules = {
            length: (p) => p.length >= normalizedMinLength,
            upper: (p) => /\p{Lu}/u.test(p),
            lower: (p) => /\p{Ll}/u.test(p),
            digit: (p) => /\p{Nd}/u.test(p),
            special: (p) => App.hasSpecialCharacter(p),
        };

        const checkEls = {};
        for (const key of Object.keys(rules)) {
            checkEls[key] = form.querySelector(`[data-check="${key}"]`);
        }
        const matchEl = form.querySelector('[data-check="match"]');

        // CSS glyphs carry no text, so each item gets a hidden state word for screen readers.
        const stateEls = new Map();
        const setItemState = (el, passed) => {
            if (!el) return;
            let stateEl = stateEls.get(el);
            if (!stateEl) {
                stateEl = document.createElement("span");
                stateEl.className = "visually-hidden";
                el.append(stateEl);
                stateEls.set(el, stateEl);
            }
            stateEl.textContent = passed ? " (met)" : " (not met)";
        };

        const validate = () => {
            const pw = passwordInput.value;
            const confirm = confirmInput.value;

            let allPassed = true;
            for (const [key, fn] of Object.entries(rules)) {
                const passed = fn(pw);
                if (checkEls[key]) {
                    checkEls[key].classList.toggle("setup-check--pass", passed);
                    checkEls[key].classList.toggle("setup-check--fail", pw.length > 0 && !passed);
                    setItemState(checkEls[key], passed);
                }
                if (!passed) allPassed = false;
            }

            const matchPassed = pw.length > 0 && confirm.length > 0 && pw === confirm;
            if (matchEl) {
                matchEl.classList.toggle("setup-check--pass", matchPassed);
                matchEl.classList.toggle("setup-check--fail", confirm.length > 0 && !matchPassed);
                setItemState(matchEl, matchPassed);
            }

            submitBtn.disabled = !(allPassed && matchPassed);
        };

        passwordInput.addEventListener("input", validate);
        confirmInput.addEventListener("input", validate);
        validate();
    };


    const readCopySource = (source) => {
        if (source instanceof HTMLInputElement || source instanceof HTMLTextAreaElement) {
            return source.value;
        }
        if (!(source instanceof HTMLElement)) {
            return "";
        }
        const items = source.querySelectorAll("li");
        return items.length > 0 ? [...items].map((item) => item.textContent.trim()).join("\n") : source.textContent.trim();
    };
    document.addEventListener("click", async (event) => {
        const button = event.target instanceof Element ? event.target.closest("[data-copy-source]") : null;
        if (!(button instanceof HTMLButtonElement)) {
            return;
        }
        const text = readCopySource(document.querySelector(button.dataset.copySource || ""));
        const status = document.querySelector(button.dataset.copyStatus || "");
        let message = "Copy failed. Select the text and copy it manually.";
        try {
            await navigator.clipboard.writeText(text);
            message = "Copied to clipboard.";
        } catch {
            // Clipboard API is unavailable on insecure origins; the message tells the user what to do.
        }
        if (status instanceof HTMLElement) {
            status.textContent = message;
        }
    });
    document.addEventListener("DOMContentLoaded", () => {
        for (const input of document.querySelectorAll('.app-body:not(.app-body--public) input[type="password"][id]')) {
            const button = document.createElement("button");
            button.type = "button";
            button.className = "btn btn-sm btn-outline-secondary mt-2";
            button.textContent = "Show password";
            button.setAttribute("aria-controls", input.id);
            button.addEventListener("click", () => {
                input.type = input.type === "password" ? "text" : "password";
                button.textContent = input.type === "password" ? "Show password" : "Hide password";
            });
            input.after(button);
        }
        const recoveryCodes = document.getElementById("recovery-codes");
        if (recoveryCodes instanceof HTMLElement) {
            document.querySelector("[data-recovery-download]")?.addEventListener("click", () => {
                const blob = new Blob([`${readCopySource(recoveryCodes)}\n`], { type: "text/plain;charset=utf-8" });
                const url = URL.createObjectURL(blob);
                const link = document.createElement("a");
                link.href = url;
                link.download = "caddybuddy-recovery-codes.txt";
                document.body.append(link);
                link.click();
                link.remove();
                window.setTimeout(() => URL.revokeObjectURL(url), 0);
            });
            document.querySelector("[data-recovery-print]")?.addEventListener("click", () => window.print());
        }
        for (const form of document.querySelectorAll("[data-password-checklist-form]")) {
            if (!(form instanceof HTMLFormElement) || !form.id) {
                continue;
            }

            App.initializePasswordChecklistValidation(`#${form.id}`);
        }
    });
})();
