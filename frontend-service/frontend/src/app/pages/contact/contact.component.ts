import { TranslatePipe } from '../../i18n/translate.pipe';
import { Component, ChangeDetectionStrategy } from '@angular/core';


@Component({
  selector: 'app-contact',
  standalone: true,
  imports: [TranslatePipe, ],
  templateUrl: './contact.component.html',
  changeDetection: ChangeDetectionStrategy.Eager,
  styleUrls: ['./contact.component.css']
})
export class ContactComponent {
  contacts = [
    {
      id: 'linkedin',
      icon: '💼',
      title: 'LinkedIn',
      description: 'Profesyonel bağlantı, iş birliği teklifleri ve kariyer odaklı iletişim için tercih edilen kanalım.',
      buttonText: 'Profili Ziyaret Et',
      url: 'https://www.linkedin.com/in/enesbuyukbas/',
      external: true
    },
    {
      id: 'email',
      icon: '✉️',
      title: 'E-posta',
      description: 'Teknik sorular, ürün geri bildirimleri ve iş birliği önerileri için doğrudan ulaşabilirsiniz.',
      buttonText: 'E-posta Gönder',
      url: 'mailto:enes_bykbss@hotmail.com',
      external: true
    }
  ];

}
