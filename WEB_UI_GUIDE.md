# 🌐 NEMESIS Web UI - Run on Your PC, Use on Your Phone

I've updated Nemesis to run as a web server you can access from any device on your network.

## **Quick Start - 3 Steps**

### **Step 1: Run Nemesis as Web Server**

On your computer, open a terminal/prompt and run:

```bash
python main.py --web
```

**What this does:**
- Starts a FastAPI web server
- Binds to all network interfaces (0.0.0.0) — accessible from your phone
- Opens a browser window on your computer
- Runs on port 8765 (default)

### **Step 2: Find Your Computer's IP Address**

You need your computer's local IP address so your phone can connect.

**Windows:**
1. Open Command Prompt (cmd)
2. Type: `ipconfig`
3. Look for "IPv4 Address" — e.g., `192.168.1.15`

**macOS/Linux:**
1. Open Terminal
2. Type: `ifconfig` or `ip addr`
3. Look for your active interface's IP — e.g., `192.168.1.15`

**Linux (alternative):**
```bash
hostname -I
```

### **Step 3: Open on Your Phone**

On your phone's browser, go to:

```
http://YOUR_COMPUTER_IP:8765
```

**Examples:**
- `http://192.168.1.15:8765`
- `http://10.0.0.5:8765`

## **What You'll See**

The web interface is **fully touch-responsive** and includes:
- 🎙 **Wake word** (or type your message)
- 💬 **Chat area** with conversation history
- 🎛 **Settings gear** to configure brain, voice, learn mode
- ⏱ **Quick chips** for common commands (music, timer, search, etc.)
- 📝 **Note-taking** functionality
- 🖥 **System commands** (open apps, timers, etc.)

## **Port Customization (Optional)**

If you want to use a different port, set the environment variable:

**Windows PowerShell:**
```powershell
$env:NEMESIS_PORT="9000"
python main.py --web
```

**Windows Command Prompt:**
```cmd
set NEMESIS_PORT=9000
python main.py --web
```

**Linux/macOS:**
```bash
export NEMESIS_PORT=9000
python main.py --web
```

Then access via: `http://YOUR_IP:9000`

## **Important Notes**

### **✅ Works On:**
- Same Wi-Fi network (most common)
- Hotspot (phone as hotspot, computer connected)
- Ethernet + Wi-Fi combinations

### **⚠️ Network Requirements:**
- Both phone and computer must be on the **same network**
- Firewall may block port 8765 — if connection fails, allow incoming connections on that port
- Some public networks (coffee shops, offices) may restrict local server access

### **🔧 If Connection Fails:**

1. **Check firewall:** Allow Python/fastapi through firewall
2. **Same network:** Ensure both devices share the same Wi-Fi
3. **Port conflict:** Try a different port: `NEMESIS_PORT=9000 python main.py --web`
4. **Antivirus:** Temporarily disable if blocking the connection

### **🛑 To Stop the Server:**
- Close the computer terminal window
- Or press `Ctrl+C` in the terminal

### **💡 Pro Tips:**

- **Bookmark** the URL on your phone for quick access
- **Use voice** by saying "Nemesis" (if wake word is enabled) or type text
- **Settings sync** — changes you make in the web UI save to `data/config.json`
- **Chat history** persists across sessions (stored in `data/chat.json`)

## **Troubleshooting**

| Problem | Solution |
|---|---|
| "This site can't reach" | Check IP address, verify both on same Wi-Fi |
| Connection times out | Allow port 8765 in firewall; try NEMESIS_PORT=9000 |
| UI looks broken on phone | The interface is already mobile-responsive — try rotating phone |
| Can't use microphone | Click the mic button in the UI, or ensure computer mic is enabled |
| Brain says "offline" | Ensure Ollama is running: `ollama serve` |

## **Your Investment**

This web UI was **already included** with Nemesis — no additional installation needed. You now have a fully functional AI assistant accessible from any phone or tablet on your network.

**Ready to try it?** Run `python main.py --web` on your computer, find your IP, and open the URL on your phone!