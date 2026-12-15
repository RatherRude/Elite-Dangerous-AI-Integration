import { 
  Component, 
  ElementRef, 
  ViewChild, 
  AfterViewInit, 
  OnDestroy, 
  NgZone 
} from '@angular/core';
import { Subscription } from 'rxjs';
import { CommonModule } from '@angular/common';
import { GenUiService } from '../../services/gen-ui.service';
import { ConfigService } from '../../services/config.service';
import { buildGenUiSandbox, DEFAULT_GENUI_THEME, GenUiTheme } from './gen-ui-sandbox';

@Component({
  selector: 'app-gen-ui-render',
  standalone: true,
  imports: [CommonModule],
  template: `
    <div style="width: 100%; height: 100%; position: relative;">
      <iframe 
        #sandbox 
        style="width: 100%; height: 100%; border: none; background: transparent;"
        title="Generated overlay"
        sandbox="allow-scripts"
        referrerpolicy="no-referrer"
      ></iframe>
    </div>
  `,
  styles: [`
    :host { 
      display: block; 
      height: 100%; 
      width: 100%; 
      position: absolute;
      top: 0;
      left: 0;
      right: 0;
      bottom: 0;
    }
  `]
})
export class GenUiRenderComponent implements AfterViewInit, OnDestroy {
  @ViewChild('sandbox') iframeRef!: ElementRef<HTMLIFrameElement>;
  
  private codeSub: Subscription | null = null;
  private stateSub: Subscription | null = null;
  private themeSub: Subscription | null = null;
  private configSub: Subscription | null = null;
  private state: any = {};
  private theme: GenUiTheme = { ...DEFAULT_GENUI_THEME };
  private enabled = false;
  private renderedCode: string | null = null;

  constructor(
    private genUiService: GenUiService,
    private configService: ConfigService,
    private ngZone: NgZone
  ) {}

  ngAfterViewInit() {
    window.addEventListener('message', this.messageHandler);
    window.addEventListener('covas-font-scale-change', this.fontScaleHandler);
    this.configSub = this.configService.config$.subscribe((config) => {
      const enabled = config?.overlay_show_hud === true;
      if (enabled === this.enabled) return;
      this.enabled = enabled;
      if (!enabled) {
        // Navigate away from the generated document, stopping scripts as well as hiding it.
        this.iframeRef.nativeElement.srcdoc = '';
        this.renderedCode = null;
      } else {
        const code = this.genUiService.getCurrentCode();
        if (code) this.rebuildSandbox(code);
      }
    });
    this.themeSub = this.configService.system$.subscribe((system) => {
      const color = (value: string | undefined, fallback: string) =>
        value && /^#[0-9a-f]{6}$/i.test(value) ? value : fallback;
      this.theme = {
        primary: color(system?.hud_accent_color, DEFAULT_GENUI_THEME.primary),
        secondary: color(system?.hud_secondary_color, DEFAULT_GENUI_THEME.secondary),
      };
      this.syncSandbox();
    });
    // 1. Subscribe to CODE changes (Rare)
    this.codeSub = this.genUiService.uiCode$.subscribe((code) => {
      if (code && this.enabled) this.rebuildSandbox(code);
    });

    // 2. Subscribe to STATE changes (Frequent)
    // We run this outside Angular to prevent triggering Change Detection 
    // on the main thread frequently.
    this.ngZone.runOutsideAngular(() => {
      this.stateSub = this.genUiService.uiState$.subscribe((state) => {
        this.state = state ?? {};
        this.syncSandbox();
      });
    });

    void this.genUiService.refreshCode().catch(error => console.error('GenUI: Unable to load saved layout', error));
  }

  ngOnDestroy() {
    this.codeSub?.unsubscribe();
    this.stateSub?.unsubscribe();
    this.themeSub?.unsubscribe();
    this.configSub?.unsubscribe();
    window.removeEventListener('message', this.messageHandler);
    window.removeEventListener('covas-font-scale-change', this.fontScaleHandler);
  }

  private messageHandler = (event: MessageEvent) => {
    // Security check: ensure message comes from our iframe
    if (event.source !== this.iframeRef.nativeElement.contentWindow) return;
    
    if (event.data?.type === 'GENUI_READY') {
      this.syncSandbox();
    } else if (event.data?.type === 'GENUI_ERROR') {
      console.error("GenUI: Iframe reported error", event.data.error);
    }
  }

  private fontScaleHandler = () => this.syncSandbox();

  /**
   * REBUILD SANDBOX
   * Destroys the current iframe document and loads a fresh one
   * with the new code and Preact libraries.
   */
  private rebuildSandbox(llmCode: string) {
    if (llmCode === this.renderedCode) return;
    this.renderedCode = llmCode;
    this.iframeRef.nativeElement.srcdoc = buildGenUiSandbox(llmCode);
  }

  /**
   * UPDATE STATE
   * Pushes data into the iframe context.
   */
  private syncSandbox() {
    if (!this.enabled) return;
    // Opaque-origin sandbox: no direct DOM access or function calls across frames.
    this.iframeRef.nativeElement.contentWindow?.postMessage({
      type: 'GENUI_UPDATE',
      state: this.state,
      theme: this.theme,
      fontSize: getComputedStyle(document.documentElement).fontSize,
    }, '*');
  }
}
