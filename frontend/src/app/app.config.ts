import { ApplicationConfig } from '@angular/core';
import { provideRouter } from '@angular/router';
import { routes } from './app.routes';

export const appConfig: ApplicationConfig = {
  providers: [
    // Adressen ohne "#" (z.B. /controller). Das setzt voraus, dass der
    // ausliefernde Webserver unbekannte Pfade auf index.html zurueckfallen
    // laesst; fuer den Docker-Build erledigt das die try_files-Zeile in
    // docker/frontend/nginx.conf, im "ng serve" der Dev-Server selbst.
    provideRouter(routes),
  ],
};
