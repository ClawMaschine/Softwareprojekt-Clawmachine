import { Routes } from '@angular/router';
import { DashboardComponent } from './pages/dashboard/dashboard.component';
import { ControllerSetupComponent } from './pages/controller-setup/controller-setup.component';

// Zwei Seiten unter einer gemeinsamen Kopfzeile (siehe app.component.html).
// Die MQTT-Verbindung haengt an der AppComponent und ueberlebt den Wechsel.
export const routes: Routes = [
  { path: '', component: DashboardComponent, title: 'Clawmachine Dashboard' },
  { path: 'controller', component: ControllerSetupComponent, title: 'Controller einrichten' },
  // Unbekannte Adresse zurueck auf die Startseite, damit ein Tippfehler in der
  // URL keine leere Seite zeigt.
  { path: '**', redirectTo: '' },
];
