import { Pipe, PipeTransform, inject } from '@angular/core';
import { LanguageService } from './language.service';

// Text must update on language switches even when the source string is unchanged.
@Pipe({ name: 'translate', standalone: true, pure: false })
export class TranslatePipe implements PipeTransform {
  private readonly language = inject(LanguageService);
  transform(source: string | null | undefined, params?: Record<string, string | number>): string {
    return this.language.translate(source, params);
  }
}
