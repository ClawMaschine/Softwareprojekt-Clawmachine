import { Component, OnInit, OnDestroy } from '@angular/core';
import { CommonModule } from '@angular/common';
import { Subscription } from 'rxjs';
import { MqttService, PairingState } from '../../services/mqtt.service';
import { ControllerPairingComponent } from '../../components/controller-pairing/controller-pairing.component';

// Eigene Seite fuer das Einrichten der Switch-2-Controller.
//
// Laeuft nicht ueber den Python-Server, sondern direkt gegen den Scanner-ESP32
// (Topics clawmachine/claw_switch2_scanner/pairing/...). Die Seite haelt nur den
// Zustand aus dem MqttService; die Darstellung macht ControllerPairingComponent.
@Component({
  selector: 'app-controller-setup',
  standalone: true,
  imports: [CommonModule, ControllerPairingComponent],
  templateUrl: './controller-setup.component.html',
})
export class ControllerSetupComponent implements OnInit, OnDestroy {
  // Kopplungszustand des Switch-2-Scanners. hasPairingState trennt "noch keine
  // Kopplung eingerichtet" von "Scanner laeuft gar nicht".
  pairingState: PairingState = {
    pairingWindowSecondsLeft: 0,
    automaticPairing: true,
    stored: [],
    connected: [],
  };
  hasPairingState = false;

  private subs: Subscription[] = [];

  constructor(private readonly mqttService: MqttService) {}

  ngOnInit(): void {
    this.subs.push(
      this.mqttService.pairingState$.subscribe(p => (this.pairingState = p)),
      this.mqttService.hasPairingState$.subscribe(h => (this.hasPairingState = h)),
    );
  }

  ngOnDestroy(): void {
    this.subs.forEach(s => s.unsubscribe());
  }
}
