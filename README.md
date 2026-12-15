# Surf-Log

Persönliches Surf-Logbuch als Home-Assistant-App (später auch als eigene Website nutzbar).

- **Sessions loggen** (Spot, Zeit, Dauer, Board, Notiz, 1–5★). Die Bedingungen im Sessionfenster
  (Welle, Swell, Windsee, Wind, Böen, Wasserstand inkl. Gezeit, Wasser-/Lufttemperatur) holt die App
  automatisch von [Open-Meteo](https://open-meteo.com) (Marine- + Wetter-API).
- **Vorhersage-Matching**: Jede Vorhersagestunde (bei Tageslicht) wird mit deinen Sessions ab 4★ am
  selben Spot verglichen (Wellenhöhe, Periode, Richtung, Windstärke, Windrichtung). Ähnelt sie eher einer
  schlechten Session (≤2★), wird der Wert gedämpft.
- **Push**: Täglich zur `alert_hour` gibt es eine Benachrichtigung pro Spot und Tag mit passendem Fenster.
- **HA-Sensoren**: `sensor.surf_alerts` (Fenster als Attribut) und `sensor.surf_sessions`.
- **24 Spots** aus der Recherche (Nord- + Ostsee) werden beim ersten Start angelegt, inkl. Profil (Swell-Richtung, ablandiger Wind, Mindesthöhe/-periode) für einen „Potenzial“-Wert je Stunde.
- **UI**: eigene Seite in der HA-Seitenleiste („Surf“), mobil optimiert: Übersicht (Favoriten mit
  Potenzial der nächsten Tage, passende Fenster), Karte (OpenStreetMap, Spots per Tipp anlegen, Marker
  verschieben), Logbuch mit Tagebuch-Text und Fotos, Spot-Seiten mit eigenen Erfahrungen/Notizen.
- **Favoriten** und eigene Spots europaweit; Fotos werden im Browser verkleinert und in `/data/photos` gespeichert.

## Installation (Home Assistant)

Einstellungen → Apps → App-Store → ⋮ → Repositories → `https://github.com/simonjuergens1/surf-log`
hinzufügen, dann „Surf-Log“ installieren und starten.

## API (für eine spätere Website)

| Methode | Pfad | Zweck |
|---|---|---|
| GET/POST | `/api/spots` | Spots |
| PUT/DELETE | `/api/spots/{id}` | Spot ändern / löschen |
| GET/POST | `/api/sessions` | Sessions (POST lädt Bedingungen) |
| PATCH/DELETE | `/api/sessions/{id}` | Bewertung usw. ändern |
| POST | `/api/sessions/{id}/refresh` | Bedingungen neu laden |
| GET | `/api/forecast/{spot_id}` | Stündliche Vorhersage mit Ähnlichkeit |
| GET | `/api/alerts` | Passende Zeitfenster aller Spots |
| POST | `/api/check?notify=true` | Sofort prüfen (+ Push) |
| GET | `/api/spots/{id}` | Spot mit Notizen, Sessions, Fotos |
| POST | `/api/spots/{id}/notes` | Eigene Erfahrung zum Spot |
| POST | `/api/sessions/{id}/photos` | Foto (Base64/Data-URL) |
| GET | `/api/photos/{id}` | Foto |
| GET | `/api/overview` | Favoriten + nächste Tage + Statistik |
| GET | `/api/export` | Alles als JSON |

Daten liegen in SQLite (`/data/surf.db`) und sind im HA-Backup enthalten.

Wetterdaten: Open-Meteo.com (CC BY 4.0) mit Modellen von DWD, ECMWF und Météo-France.
