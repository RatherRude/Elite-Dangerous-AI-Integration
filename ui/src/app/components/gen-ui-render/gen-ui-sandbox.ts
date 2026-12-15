export interface GenUiTheme {
    primary: string;
    secondary: string;
}

export const DEFAULT_GENUI_THEME: GenUiTheme = {
    primary: "#ff7500",
    secondary: "#14f5ff",
};

/** Code is passed as a string, never interpolated into an HTML script element. */
export function buildGenUiSandbox(code: string): string {
    const source = JSON.stringify(code).replace(/</g, "\\u003c");
    return `<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' https://cdn.tailwindcss.com https://esm.sh blob:; style-src 'unsafe-inline'; img-src data: blob:; connect-src 'none'; base-uri 'none'; form-action 'none';">
    <meta name="referrer" content="no-referrer">
    <meta name="color-scheme" content="only dark">
    <script src="https://cdn.tailwindcss.com"></script>
    <style>
        :root {
            color-scheme: only dark;
            --ui-primary: ${DEFAULT_GENUI_THEME.primary};
            --ui-secondary: ${DEFAULT_GENUI_THEME.secondary};
            --hud-orange: var(--ui-primary);
            --hud-cyan: var(--ui-secondary);
        }
        html, body { background: transparent !important; overflow: visible; margin: 0; padding: 0; }
        body { color: var(--ui-primary); }
        ::-webkit-scrollbar { display: none; }
    </style>
</head>
<body>
    <div id="app-root"></div>
    <script>
        let currentState = {};
        let currentTheme = ${JSON.stringify(DEFAULT_GENUI_THEME)};
        function renderApp() {
            if (!window.App || !window.preactRender) return;
            try {
                window.preactRender(window.h(window.App, { state: currentState, theme: currentTheme }), document.getElementById('app-root'));
            } catch (error) {
                window.parent.postMessage({ type: 'GENUI_ERROR', error: String(error) }, '*');
            }
        }
        window.addEventListener('message', (event) => {
            if (event.source !== window.parent || event.data?.type !== 'GENUI_UPDATE') return;
            currentState = event.data.state || {};
            const theme = event.data.theme;
            if (theme && /^#[0-9a-f]{6}$/i.test(theme.primary) && /^#[0-9a-f]{6}$/i.test(theme.secondary)) {
                currentTheme = { primary: theme.primary, secondary: theme.secondary };
                document.documentElement.style.setProperty('--ui-primary', theme.primary);
                document.documentElement.style.setProperty('--ui-secondary', theme.secondary);
            }
            if (/^[0-9.]+px$/.test(event.data.fontSize)) {
                document.documentElement.style.fontSize = event.data.fontSize;
            }
            renderApp();
        });
    </script>
    <script type="module">
        try {
            const { h, render } = await import('https://esm.sh/preact@10.19.3');
            const { default: htm } = await import('https://esm.sh/htm@3.1.1');
            window.html = htm.bind(h);
            window.h = h;
            window.preactRender = render;
            const source = ${source};
            const url = URL.createObjectURL(new Blob([source, '\\nexport default App;'], { type: 'text/javascript' }));
            try {
                window.App = (await import(url)).default;
                if (typeof window.App !== 'function') throw new Error('No App component found.');
            } finally {
                URL.revokeObjectURL(url);
            }
            window.parent.postMessage({ type: 'GENUI_READY' }, '*');
        } catch (error) {
            document.getElementById('app-root').textContent = 'Unable to load GenUI: ' + String(error);
            window.parent.postMessage({ type: 'GENUI_ERROR', error: String(error) }, '*');
        }
    </script>
</body>
</html>`;
}
