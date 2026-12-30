import { Component, OnDestroy, ElementRef, ViewChild, AfterViewInit } from "@angular/core";
import { DomSanitizer, SafeHtml } from "@angular/platform-browser";
import { TauriService } from "../services/tauri.service";
import { Subscription, combineLatest } from "rxjs";
import { CommonModule } from "@angular/common";
import {PngTuberService} from "../services/pngtuber.service";
import {ChatMessage, ChatService, chatSpeakerName} from "../services/chat.service";
import {AvatarService} from "../services/avatar.service";
import {CharacterService} from "../services/character.service";
import {Config, ConfigService} from "../services/config.service";
import {GenUiRenderComponent} from "../components/gen-ui-render/gen-ui-render.component";
import { EventService } from "../services/event.service";
import { ProjectionsService } from "../services/projections.service";
import { hostPresentsSpeech, selectedSpeechProvider } from '../services/plugin-settings';

@Component({
  selector: "app-overlay-view",
  standalone: true,
  imports: [CommonModule, GenUiRenderComponent],
  templateUrl: "./overlay-view.component.html",
  styleUrl: "./overlay-view.component.css",
})
export class OverlayViewComponent implements OnDestroy, AfterViewInit {
  @ViewChild('pngtuberElement', { static: false }) pngtuberElement?: ElementRef<HTMLDivElement>;
  @ViewChild('svgTuberElement', { static: false }) svgTuberElement?: ElementRef<HTMLDivElement>;
  private readonly svgStateClasses = ['listening', 'speaking', 'thinking', 'acting'];

  action = 'idle'
  runMode = 'configuring'
  chat: ChatMessage[] = []
  isCallActive = false

  /** Injected SVG markup; state classes are mirrored onto the root `<svg>` when present. */
  sanitizedSvg: SafeHtml | null = null;

  private baseAvatarUrl: string | null = null;
  private baseAvatarMime: string | null = null;
  private callAvatarUrl: string | null = null;
  private callAvatarMime: string | null = null;
  private callAvatarId: string | null = null;
  private callAvatarRequestSeq = 0;
  private scriptedAvatarUrl: string | null = null;
  private scriptedAvatarMime: string | null = null;
  private scriptedAvatarId: string | null = null;
  private scriptedAvatarRequestSeq = 0;
  private svgFetchSeq = 0;
  private subscriptions: Subscription[] = [];

  // Overlay display settings
  avatarPosition: 'left' | 'right' = 'right';
  avatarScale: number = 1;
  readonly avatarBaseWidth = 250;
  avatarShow: boolean = true;
  chatShow: boolean = true;
  isStreamerWindow: boolean = false;
  private isInitialized: boolean = false;

  constructor(
    private tauriService: TauriService,
    private pngTuberService: PngTuberService,
    private chatService: ChatService,
    private avatarService: AvatarService,
    private characterService: CharacterService,
    private configService: ConfigService,
    private eventService: EventService,
    private projectionsService: ProjectionsService,
    private sanitizer: DomSanitizer,
  ) {
    this.isStreamerWindow = this.getStreamerWindowFlag();

    // Subscribe to run mode changes
    this.subscriptions.push(
      pngTuberService.runMode$.subscribe((mode)=>{
        this.runMode = mode
      })
    );
    
    // Subscribe to action changes
    this.subscriptions.push(
      pngTuberService.action$.subscribe((action)=>{
        this.action = action
        this.applySvgStateClass();
      })
    );
    
    // Subscribe to chat changes
    this.subscriptions.push(
      pngTuberService.chatPreview$.subscribe(preview=>{
        this.chat = preview;
      })
    );
    
    // Keep URL + MIME in sync (PNG sprite vs inline SVG)
    this.subscriptions.push(
      combineLatest([characterService.avatarUrl$, characterService.avatarMime$]).subscribe(
        ([avatarUrl, mime]) => {
          this.baseAvatarUrl = avatarUrl;
          this.baseAvatarMime = mime;
          this.refreshAvatarDisplay();
        },
      ),
    );
    this.subscriptions.push(
      projectionsService.quests$.subscribe((quests) => {
        const activeCall = quests?.active_call ?? null;
        const wasActive = this.isCallActive;
        const nextActive = Boolean(activeCall && !activeCall.paused);
        const nextCallAvatarRef = nextActive
          ? (activeCall?.participants?.[0]?.avatar_url || null)
          : null;
        this.isCallActive = nextActive;
        if (nextActive) {
          if (!wasActive || this.callAvatarId !== nextCallAvatarRef) {
            this.clearScriptedAvatar(false);
          }
          void this.setCallAvatar(nextCallAvatarRef);
        } else {
          if (wasActive) {
            this.clearScriptedAvatar(false);
          }
          this.clearCallAvatar();
        }
        this.applySvgStateClass();
      }),
    );
    this.subscriptions.push(
      chatService.chatMessage$.subscribe((msg) => {
        if (!msg) {
          return;
        }
        const avatarRef = msg.avatar_id ?? msg.avatar_url;
        if (msg.role === "npc_message" || msg.role === 'covas' || (msg.role === 'plugin' && avatarRef)) {
          void this.setScriptedAvatar(avatarRef);
        }
      }),
    );
    this.subscriptions.push(
      eventService.events$.subscribe((messages) => {
        const message = messages.at(-1);
        if (!message) {
          return;
        }
        if (message.event.kind === "assistant_completed") {
          this.clearScriptedAvatar();
        }
      }),
    );

    // Subscribe to config changes to get overlay settings
    this.subscriptions.push(
      combineLatest([configService.config$, configService.plugin_model_providers$]).subscribe(([config, providers]) => {
        if (config) {
          this.setAvatarDisplayFromPosition(config.overlay_position || 'right');
          const hostSpeech = hostPresentsSpeech(config.tts_provider, selectedSpeechProvider(config.tts_provider, providers));
          this.avatarShow = hostSpeech && config.overlay_show_avatar !== false;
          this.chatShow = hostSpeech && config.overlay_show_chat !== false;
          this.refreshAvatarDisplay();
          this.isInitialized = true;
        } else if (!this.isInitialized) {
          // Reset to defaults if no character and not yet initialized
          this.setAvatarDisplayFromPosition('right');
          this.avatarShow = true;
          this.chatShow = true;
          this.refreshAvatarDisplay();
        }
      })
    );

    // Make sure the background is transparent
    document.body.style.backgroundColor = "transparent";
    document.documentElement.style.backgroundColor = "transparent";
  }

  private getStreamerWindowFlag(): boolean {
    if (new URLSearchParams(window.location.search).get("streamer") === "1") {
      return true;
    }
    const queryIndex = window.location.hash.indexOf("?");
    if (queryIndex === -1) {
      return false;
    }
    return new URLSearchParams(window.location.hash.slice(queryIndex + 1)).get("streamer") === "1";
  }
  
  ngAfterViewInit() {
    this.refreshAvatarDisplay();
    this.applySvgStateClass();
    this.tauriService.send_command({
      type: "init_overlay",
      timestamp: new Date().toISOString(),
      index:0,
    })
  }
  
  ngOnDestroy() {
    // Clean up subscriptions
    this.subscriptions.forEach(sub => sub.unsubscribe());
    
    // Clean up overlay-owned avatar object URLs
    if (this.scriptedAvatarUrl && this.avatarService.isObjectUrl(this.scriptedAvatarUrl)) {
      URL.revokeObjectURL(this.scriptedAvatarUrl);
    }
    if (this.callAvatarUrl && this.avatarService.isObjectUrl(this.callAvatarUrl)) {
      URL.revokeObjectURL(this.callAvatarUrl);
    }
  }

  /** During an active call, keep the character visible in listening state instead of hiding on idle. */
  get displayAction(): string {
    return this.isCallActive && this.action === "idle" ? "listening" : this.action;
  }
  
  /** SVG avatars are embedded so internal style state selectors (e.g. `.listening .eye-base`) apply. */
  get avatarUsesInlineSvg(): boolean {
    return this.effectiveAvatarMimePrimary() === "image/svg+xml";
  }

  /** SVG defines listening | speaking | thinking | acting — map idle to listening. */
  get svgAnimationClass(): string {
    return this.displayAction === "idle" ? "listening" : this.displayAction;
  }

  private effectiveAvatarMimePrimary(): string | null {
    const mime = this.scriptedAvatarUrl
      ? this.scriptedAvatarMime
      : (this.isCallActive && this.callAvatarUrl
        ? this.callAvatarMime
        : (this.baseAvatarMime ?? this.characterService.getAvatarMime()));
    if (!mime) {
      return null;
    }
    return mime.trim().toLowerCase().split(";")[0]?.trim() ?? null;
  }

  private effectiveAvatarUrl(): string | null {
    if (this.scriptedAvatarUrl) {
      return this.scriptedAvatarUrl;
    }
    if (this.isCallActive && this.callAvatarUrl) {
      return this.callAvatarUrl;
    }
    return this.baseAvatarUrl ?? this.characterService.getAvatarUrl();
  }

  private setAvatarDisplayFromPosition(position: Config['overlay_position'] | string): void {
    const [side, size = 'large'] = position.split("-");
    this.avatarPosition = side === 'left' ? 'left' : 'right';
    switch (size) {
      case 'small':
        this.avatarScale = 0.5;
        break;
      case 'medium':
        this.avatarScale = 0.75;
        break;
      default:
        this.avatarScale = 1;
        break;
    }
  }

  private refreshAvatarDisplay(): void {
    setTimeout(() => {
      if (!this.avatarShow) {
        return;
      }
      const url = this.effectiveAvatarUrl();
      if (this.avatarUsesInlineSvg && url) {
        void this.loadInlineSvg(url);
        return;
      }
      this.svgFetchSeq += 1;
      this.sanitizedSvg = null;
      this.applyPngTuberBackground();
    }, 10);
  }

  private applyPngTuberBackground(): void {
    const el = this.pngtuberElement?.nativeElement;
    if (!this.avatarShow || !el) {
      return;
    }
    const url = this.effectiveAvatarUrl();
    if (url) {
      el.style.backgroundImage = `url('${url}')`;
    }
  }

  private async loadInlineSvg(url: string): Promise<void> {
    const seq = ++this.svgFetchSeq;
    try {
      const res = await fetch(url);
      const text = await res.text();
      if (
        seq !== this.svgFetchSeq ||
        url !== this.effectiveAvatarUrl() ||
        this.effectiveAvatarMimePrimary() !== "image/svg+xml"
      ) {
        return;
      }
      const safe = this.stripScriptsFromSvg(this.syncSvgRootClass(text, this.svgAnimationClass));
      this.sanitizedSvg = this.sanitizer.bypassSecurityTrustHtml(safe);
      setTimeout(() => this.applySvgStateClass());
    } catch (err) {
      console.error("Overlay: failed to load SVG avatar", err);
      if (seq === this.svgFetchSeq) {
        this.sanitizedSvg = null;
      }
    }
  }

  private syncSvgRootClass(svg: string, stateClass: string): string {
    return svg.replace(/<svg\b([^>]*)>/i, (_m, attrs: string) => {
      const classMatch = attrs.match(/\sclass\s*=\s*(["'])(.*?)\1/i);
      const preservedClasses = classMatch?.[2]
        .split(/\s+/)
        .filter(Boolean)
        .filter((className) => !this.svgStateClasses.includes(className)) ?? [];
      const nextAttrs = attrs.replace(/\sclass\s*=\s*(["']).*?\1/i, "").trim();
      const nextClasses = [...preservedClasses, stateClass];
      const classAttr = ` class="${nextClasses.join(" ")}"`;
      return nextAttrs ? `<svg ${nextAttrs}${classAttr}>` : `<svg${classAttr}>`;
    });
  }

  private stripScriptsFromSvg(svg: string): string {
    return svg.replace(/<script[\s\S]*?>[\s\S]*?<\/script>/gi, "");
  }

  private applySvgStateClass(): void {
    const root = this.svgTuberElement?.nativeElement;
    if (!root || !this.avatarUsesInlineSvg) {
      return;
    }

    const svg = root.querySelector('svg');
    if (!svg) {
      return;
    }

    svg.classList.remove(...this.svgStateClasses);
    svg.classList.add(this.svgAnimationClass);
  }

  private async setCallAvatar(avatarRef: string | null): Promise<void> {
    if (!avatarRef) {
      this.clearCallAvatar();
      return;
    }
    if (this.callAvatarId === avatarRef && this.callAvatarUrl) {
      this.refreshAvatarDisplay();
      return;
    }
    const requestSeq = ++this.callAvatarRequestSeq;
    try {
      const meta = await this.avatarService.getAvatarWithMime(avatarRef);
      if (requestSeq !== this.callAvatarRequestSeq) {
        if (meta?.url && this.avatarService.isObjectUrl(meta.url)) {
          URL.revokeObjectURL(meta.url);
        }
        return;
      }
      if (!meta?.url) {
        this.clearCallAvatar();
        return;
      }
      if (
        this.callAvatarUrl &&
        this.callAvatarUrl !== meta.url &&
        this.avatarService.isObjectUrl(this.callAvatarUrl)
      ) {
        URL.revokeObjectURL(this.callAvatarUrl);
      }
      this.callAvatarId = avatarRef;
      this.callAvatarUrl = meta.url;
      this.callAvatarMime = meta.mimeType;
      this.refreshAvatarDisplay();
    } catch (error) {
      console.error("Error loading call avatar:", error);
      this.clearCallAvatar();
    }
  }

  private clearCallAvatar(): void {
    this.callAvatarRequestSeq += 1;
    this.callAvatarId = null;
    this.callAvatarMime = null;
    if (this.callAvatarUrl && this.avatarService.isObjectUrl(this.callAvatarUrl)) {
      URL.revokeObjectURL(this.callAvatarUrl);
    }
    this.callAvatarUrl = null;
    this.refreshAvatarDisplay();
  }

  private async setScriptedAvatar(avatarRef?: string): Promise<void> {
    if (!avatarRef) {
      this.clearScriptedAvatar();
      return;
    }
    if (this.isCallActive && avatarRef === this.callAvatarId && this.callAvatarUrl) {
      this.clearScriptedAvatar();
      return;
    }
    if (this.scriptedAvatarId === avatarRef && this.scriptedAvatarUrl) {
      return;
    }
    const requestSeq = ++this.scriptedAvatarRequestSeq;
    try {
      const meta = await this.avatarService.getAvatarWithMime(avatarRef);
      if (requestSeq !== this.scriptedAvatarRequestSeq) {
        if (meta?.url && this.avatarService.isObjectUrl(meta.url)) {
          URL.revokeObjectURL(meta.url);
        }
        return;
      }
      if (!meta?.url) {
        this.clearScriptedAvatar();
        return;
      }
      if (
        this.scriptedAvatarUrl &&
        this.scriptedAvatarUrl !== meta.url &&
        this.avatarService.isObjectUrl(this.scriptedAvatarUrl)
      ) {
        URL.revokeObjectURL(this.scriptedAvatarUrl);
      }
      this.scriptedAvatarId = avatarRef;
      this.scriptedAvatarUrl = meta.url;
      this.scriptedAvatarMime = meta.mimeType;
      this.refreshAvatarDisplay();
    } catch (error) {
      console.error("Error loading scripted dialog avatar:", error);
      this.clearScriptedAvatar();
    }
  }

  private clearScriptedAvatar(refresh = true): void {
    this.scriptedAvatarRequestSeq += 1;
    this.scriptedAvatarId = null;
    this.scriptedAvatarMime = null;
    if (this.scriptedAvatarUrl && this.avatarService.isObjectUrl(this.scriptedAvatarUrl)) {
      URL.revokeObjectURL(this.scriptedAvatarUrl);
    }
    this.scriptedAvatarUrl = null;
    if (refresh) {
      this.refreshAvatarDisplay();
    }
  }

  public getLogColor(role: string): string {
    switch (role.toLowerCase()) {
      case "error":
        return "red";
      case "warn":
        return "orange";
      case "info":
        return "#9C27B0";
      case "covas":
        return "#2196F3";
      case "event":
        return "#4CAF50";
      case "cmdr":
        return "#E91E63";
      case "action":
        return "#FF9800";
      case "npc_message":
        return "#2196F3";
      case "plugin":
        return "#9C27B0";
      default:
        return "inherit";
    }
  }

  readonly getDisplayName = chatSpeakerName;
}
