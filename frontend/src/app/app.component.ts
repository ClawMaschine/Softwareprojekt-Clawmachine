import { Component, OnInit, OnDestroy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { RouterOutlet, RouterLink, RouterLinkActive } from '@angular/router';
import { Subscription, interval } from 'rxjs';
import { MqttService, ConnectionStatus, DeviceState } from './services/mqtt.service';
import { environment } from '../environments/environment';

// Rahmen um alle Seiten: Kopfzeile, Navigation, Broker-Leiste.
//
// Die MQTT-Verbindung wird bewusst HIER aufgebaut und nicht in den einzelnen
// Seiten. Diese Komponente bleibt beim Seitenwechsel stehen, die Seiten im
// Router-Outlet werden ausgetauscht. Laege der Verbindungsaufbau dort, wuerde
// jeder Klick auf einen Navigationslink die Verbindung neu aufbauen.
@Component({
  selector: 'app-root',
  standalone: true,
  imports: [CommonModule, FormsModule, RouterOutlet, RouterLink, RouterLinkActive],
  templateUrl: './app.component.html',
  styleUrl: './app.component.css',
})
export class AppComponent implements OnInit, OnDestroy {
  brokerUrl = `ws://${window.location.hostname}:${environment.mqttWebsocketPort}`;
  connectionStatus: ConnectionStatus = 'disconnected';

  // Nur fuer den Zaehler "x / y Geräte online" in der Kopfzeile. Die Liste
  // selbst zeigt das Dashboard.
  devices: DeviceState[] = [];

  private subs: Subscription[] = [];

  constructor(readonly mqttService: MqttService) {}

  ngOnInit(): void {
    this.subs.push(
      this.mqttService.connectionStatus$.subscribe(s => (this.connectionStatus = s)),
      this.mqttService.devices$.subscribe(d => (this.devices = d)),
      // Sekuendlich neu zeichnen, damit der Online-Zaehler nicht stehenbleibt,
      // wenn ein Geraet still wegfaellt.
      interval(1000).subscribe(() => {
        this.devices = [...this.mqttService.devices$.value];
      }),
    );
    this.mqttService.connect(this.brokerUrl);
  }

  ngOnDestroy(): void {
    this.subs.forEach(s => s.unsubscribe());
    this.mqttService.disconnect();
  }

  onConnect(): void {
    this.mqttService.connect(this.brokerUrl);
  }

  onDisconnect(): void {
    this.mqttService.disconnect();
  }

  get statusLabel(): string {
    const map: Record<ConnectionStatus, string> = {
      disconnected: 'Getrennt',
      connecting:   'Verbinde …',
      connected:    'Verbunden',
      error:        'Fehler',
    };
    return map[this.connectionStatus];
  }

  get onlineCount(): number {
    return this.devices.filter(d => d.isOnline).length;
  }
}
