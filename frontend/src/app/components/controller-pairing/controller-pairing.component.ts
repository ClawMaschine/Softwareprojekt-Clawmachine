import { Component, Input, OnChanges } from '@angular/core';
import { CommonModule } from '@angular/common';
import { MqttService, PairedControllerState, PairingState } from '../../services/mqtt.service';

// Eine Zeile in der Liste: entweder ein gerade verbundener Controller oder
// eine gespeicherte Kopplung, die sich nicht gemeldet hat.
//
// Beides in EINER Liste, weil der Verwalter beides als "dieser Controller
// gehoert zur Maschine" versteht. Zwei getrennte Listen hatten dieselbe
// Adresse doppelt gezeigt, sobald ein gekoppelter Controller verbunden war.
export interface ControllerRow {
  address: string;
  name: string;
  batteryPercent: number;
  isConnected: boolean;
  // Liegt ein Schluessel im NVS des ESP32? Nur dann kommt der Controller nach
  // einem Tastendruck von selbst zurueck.
  isStored: boolean;
  // Welche Haelfte: bestimmt Farbe und Form der Silhouette.
  side: 'left' | 'right' | 'unknown';
}

@Component({
  selector: 'app-controller-pairing',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './controller-pairing.component.html',
  styleUrl: './controller-pairing.component.css',
})
export class ControllerPairingComponent implements OnChanges {
  @Input({ required: true }) state!: PairingState;

  // Hat sich der Scanner schon gemeldet? Ohne diese Unterscheidung sieht ein
  // ausgeschalteter Scanner genauso aus wie einer ohne gespeicherte Kopplung.
  @Input({ required: true }) hasState!: boolean;

  // Als Felder und nicht als Array-Literale im Template: ein Literal dort ist
  // bei jedem Change-Detection-Lauf ein neues Array, *ngFor zeichnet die
  // Elemente dann jedes Mal neu - und beim Lauflicht des Suchbildschirms
  // beginnt damit auch die Animation jedes Mal von vorn.
  readonly searchLedIndexes = [0, 1, 2, 3];
  readonly batteryCellIndexes = [1, 2, 3, 4];

  // Bewusst ein Feld und kein Getter: ein Getter, der bei jedem Aufruf neue
  // Objekte baut, laesst *ngFor in JEDEM Change-Detection-Lauf alle Karten neu
  // zeichnen. Neu berechnet wird nur, wenn sich der Zustand wirklich aendert.
  rows: ControllerRow[] = [];

  constructor(private readonly mqttService: MqttService) {}

  ngOnChanges(): void {
    this.rows = this.buildRows();
  }

  get isPairingWindowOpen(): boolean {
    return this.state.pairingWindowSecondsLeft > 0;
  }

  // Verbundene zuerst, danach die gespeicherten, die gerade schlafen.
  private buildRows(): ControllerRow[] {
    const connectedRows = this.state.connected.map(controller =>
      this.toRow(controller, true, this.state.stored.includes(controller.address)),
    );

    const connectedAddresses = new Set(this.state.connected.map(c => c.address));
    const sleepingRows = this.state.stored
      .filter(address => !connectedAddresses.has(address))
      .map(address => this.toRow({ address, name: '', batteryPercent: -1 }, false, true));

    return [...connectedRows, ...sleepingRows];
  }

  private toRow(
    controller: PairedControllerState,
    isConnected: boolean,
    isStored: boolean,
  ): ControllerRow {
    return {
      address: controller.address,
      name: controller.name || 'Joy-Con 2',
      batteryPercent: controller.batteryPercent,
      isConnected,
      isStored,
      side: this.sideFromName(controller.name),
    };
  }

  // Der Name kommt aus CONTROLLER_SPECIFIC_REPORTS der Firmware, z.B.
  // "Joy-Con 2 (L)". Steht nichts drin (schlafende Kopplung), bleibt die
  // Silhouette neutral - raten waere hier schlimmer als nichts zu zeigen.
  private sideFromName(name: string): 'left' | 'right' | 'unknown' {
    if (name.includes('(L)')) return 'left';
    if (name.includes('(R)')) return 'right';
    return 'unknown';
  }

  // Die Switch zeigt den Akkustand in vier Stufen statt als Prozentzahl.
  // -1 heisst "noch kein Report angekommen".
  batterySteps(percent: number): number {
    if (percent < 0) return 0;
    if (percent >= 70) return 4;
    if (percent >= 50) return 3;
    if (percent >= 30) return 2;
    return 1;
  }

  startPairing(): void {
    this.mqttService.startPairing();
  }

  forget(address: string): void {
    this.mqttService.forgetController(address);
  }

  toggleAutomaticPairing(): void {
    this.mqttService.setAutomaticPairing(!this.state.automaticPairing);
  }
}
