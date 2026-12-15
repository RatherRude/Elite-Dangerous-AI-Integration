# Generated overlay layouts (GenUI)

Open **Advanced → Overlay → Generated overlay layout** to manage GenUI. The enable and lock toggles are also available under **Advanced → Agent LLM Settings**; import/export are only available under **Advanced → Overlay**. Cost warnings are hidden while locked.

- **Enable GenUI** shows the saved layout. Disabling it stops the generated UI without deleting it.
- **Lock layout** keeps an enabled layout visible and updating with game state, but removes the AI's GenUI action. Generation, reset, and AI undo are blocked. Locking during generation prevents its result from being saved.
- **Export GenUI** downloads the complete current component collection as a `.genui.json` file. Only source code and format metadata are exported, not application configuration or a game-state snapshot.
- **Import GenUI** validates and replaces the current layout without an LLM call. Manual import/export remain available when disabled or locked. Previous layouts are retained: enable and unlock GenUI, then ask COVAS to undo the latest overlay change to restore the previous one. UI Actions must also be enabled for AI editing or undo.

## Sharing safely

Layouts contain executable JavaScript and receive live game state. Only import layouts from sources you trust. Rendering validation checks compatibility, not safety. The generated document is isolated from the parent app and browser storage, with restricted resource loading, but this is not a guarantee that arbitrary shared code is safe or cannot freeze its renderer.

Files use format `covas-next-genui`, version `1`, and a `code` string containing the full component collection. Imports accept files up to 2 MiB and source code up to 1 MiB (UTF-8).

## Theme colors

Components can use these CSS custom properties in styles and Tailwind arbitrary values:

```js
const App = ({ state, theme }) => html`
  <div class="border border-[var(--ui-secondary)] text-[var(--ui-primary)]">
    ${state.Cargo?.Count ?? 0}
  </div>
`;
```

`--ui-primary` and `--ui-secondary` follow the application's primary and secondary HUD colors, including in separate overlay windows. They update without regenerating the layout. The colors are also available as `theme.primary` and `theme.secondary` on the root component; forward `theme` to helpers if needed. SSR validation supplies fallback theme values without requiring a DOM.

Existing layouts that hardcode colors keep those colors until edited to use the variables.
