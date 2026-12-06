# HA Lüftungsassistent Bootstrap

![Lüftungsassistent](custom_components/lueftungsassistent_bootstrap/brand/logo.png)

Der Bootstrap wird als benutzerdefiniertes Repository (Kategorie **Integration**)
installiert. Seit Home Assistant 2026.11 geht das über den Marketplace, vorher über HACS. Er enthält keine Lüftungslogik, privaten Releasepakete oder Zugangsdaten.
Seine Home-Assistant-Oberfläche und die Tokenübergabe basieren auf dem
[Klimastatistik-Bootstrap](https://github.com/HomeAssistant-Klimastatistik/ha-klimastatistik-bootstrap).

1. In Home Assistant unter **Einstellungen → Marketplace → Aus Link hinzufügen** das Repository
   `https://github.com/HomeAssistant-Raumklima/ha-lueftungsassistent-bootstrap` hinzufügen
   und **HA Lüftungsassistent Bootstrap** installieren. Auf älteren HA-Versionen in HACS
   **Benutzerdefinierte Repositorys → Integration** wählen. Dann Home Assistant neu starten.
   [Repository direkt in Home Assistant öffnen](https://my.home-assistant.io/redirect/hacs_repository/?owner=HomeAssistant-Raumklima&repository=ha-lueftungsassistent-bootstrap&category=integration).
2. Unter **Einstellungen → Geräte & Dienste → Integration hinzufügen** den
   **HA Lüftungsassistent Bootstrap** auswählen. Einen Fine-grained GitHub-Token
   mit **Contents: Read-only** ausschließlich für das private Repository
   `HomeAssistant-Raumklima/ha-lueftungsassistent-distribution` eingeben.
   Für Vorabversionen den Kanal **Closed Beta** wählen.
3. Das angezeigte Ziel-Release kontrollieren und bestätigen. Das Bootstrap
   lädt das GitHub-Release, prüft Manifest und SHA-256 und installiert es.
   Bei einer unterstützten vorhandenen Installation wird der bisherige
   Dateiordner als Sicherung erhalten.
4. Über den Reparaturhinweis Home Assistant neu starten. Bestehende
   Integrationseinträge, Entitäten und Einstellungen bleiben bestehen.
   Nur bei einer Neuinstallation ist der Lüftungsassistent danach einmal
   unter **Geräte & Dienste** einzurichten.
5. Die Integration übernimmt den Token lokal und entfernt die vorläufige
   Bootstrap-Kopie. Weitere Updates erscheinen direkt in Home Assistant.

Nicht unterstützte Bestandsdateien werden nicht überschrieben. Ohne Leserecht
oder bei ungültigen Dateien findet keine Installation statt. Stable lädt
keine Prereleases. Token bitte niemals in GitHub-Issues oder Chats teilen.

## Token erneuern

Unter **Einstellungen → Geräte & Dienste → HA Lüftungsassistent Bootstrap**
im Menü **Neu konfigurieren** wählen. Den neuen Token eintragen. Das ist
keine Neuinstallation; vorhandene Konfigurationen bleiben unverändert.
