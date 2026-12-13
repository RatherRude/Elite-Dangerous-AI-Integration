import { Directive, Input, OnDestroy } from '@angular/core';
import { AvatarService } from '../../services/avatar.service';

@Directive({
    selector: 'img[appCharacterAvatar]',
    standalone: true,
    host: {
        '[attr.src]': 'url',
        '[class.avatar-preview-image--single]': 'svg',
    },
})
export class CharacterAvatarDirective implements OnDestroy {
    url?: string;
    svg = false;
    private revision = 0;

    constructor(private avatars: AvatarService) {}

    @Input() set appCharacterAvatar(value: string | null | undefined) {
        this.release();
        const revision = this.revision;
        const fallback = 'assets/cn_avatar_default.png';
        this.avatars.getAvatarWithMime(value || fallback).catch(() => null).then(avatar => {
            if (revision !== this.revision) {
                if (avatar && this.avatars.isObjectUrl(avatar.url)) URL.revokeObjectURL(avatar.url);
                return;
            }
            this.svg = avatar?.mimeType === 'image/svg+xml';
            this.url = avatar?.url || fallback;
        });
    }

    private release() {
        this.revision++;
        if (this.url && this.avatars.isObjectUrl(this.url)) URL.revokeObjectURL(this.url);
        this.url = undefined;
    }

    ngOnDestroy() { this.release(); }
}
