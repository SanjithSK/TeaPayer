# Installing ChaiRound on iPhone (from Windows, no Mac required)

## 1. Download the unsigned IPA from GitHub Actions
1. Push your repository to GitHub (`main` branch).
2. Open **GitHub → Actions → Build iOS Unsigned IPA**.
3. Click the latest successful run (or click **Run workflow**).
4. Under **Artifacts**, download **ChaiRound-unsigned-ipa** and unzip it to get `ChaiRound-unsigned.ipa`.

## 2. Install on iPhone using Sideloadly (Windows)
1. Install **iTunes** (direct Apple download, NOT Microsoft Store) and **Sideloadly** on Windows.
2. Connect your iPhone to Windows with a USB cable and tap **Trust This Computer**.
3. Open **Sideloadly**:
   - Drag and drop `ChaiRound-unsigned.ipa` into the IPA box.
   - Enter your **Apple ID** email (free Apple IDs work; apps last 7 days before refreshing).
   - Click **Start** and enter your Apple ID password / 2FA code when prompted.
4. On your iPhone:
   - Go to **Settings → General → VPN & Device Management**.
   - Tap your Apple ID under *Developer App* → **Trust**.
   - For iOS 16+: enable **Developer Mode** under **Settings → Privacy & Security → Developer Mode** and restart.
5. Open **ChaiRound** on your iPhone!

> **Refreshing after 7 days:** With a free Apple ID, reconnect your iPhone to Sideloadly once every 7 days and click Start again (your login stays intact).

## 3. Google Sign-In Setup (Android & iOS)

### Identifiers
- **Android package name**: `io.chairound.chairound`
- **iOS bundle ID**: `io.chairound.chairound`

### Get Android Debug SHA-1 (Windows)
```powershell
keytool -list -v -keystore "$env:USERPROFILE\.android\debug.keystore" -alias androiddebugkey -storepass android -keypass android
```

### Get Android Release SHA-1
```powershell
keytool -list -v -keystore path\to\your-release-keystore.jks -alias your-key-alias
```
*(Never commit `.jks` keystores or passwords to GitHub.)*

### Google Cloud Console Steps
1. Open **Google Cloud Console → APIs & Services → Credentials**.
2. Create **OAuth 2.0 Client IDs**:
   - **Web client ID** → put in server `.env` as `GOOGLE_CLIENT_ID` (also used as `GOOGLE_SERVER_CLIENT_ID` in Flutter).
   - **Android client ID** → package `io.chairound.chairound` + your SHA-1 → put in server `.env` as `GOOGLE_ANDROID_CLIENT_ID`.
   - **iOS client ID** → bundle ID `io.chairound.chairound` → put in server `.env` as `GOOGLE_IOS_CLIENT_ID`.
3. Copy the iOS client's **iOS URL scheme** (`com.googleusercontent.apps.<id>`) into `mobile/ios/Runner/Info.plist` under `CFBundleURLTypes`.
4. Add `GOOGLE_SERVER_CLIENT_ID` and `GOOGLE_IOS_CLIENT_ID` as GitHub Repository Variables (**Settings → Secrets and variables → Actions → Variables**) before running the IPA workflow.

## 4. Deploying the New Mobile APIs to the Live Server
The mobile app requires the updated JWT endpoints on `https://chairound.69.62.82.206.sslip.io/`:
```bash
cd /opt/backup/backup/TeaPayer
git pull origin main
.venv/bin/pip install -r requirements.txt
.venv/bin/python manage.py migrate --noinput
.venv/bin/python manage.py collectstatic --noinput
sudo systemctl restart chairound-web chairound-worker chairound-beat
```
