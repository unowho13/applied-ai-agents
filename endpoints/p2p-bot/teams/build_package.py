"""Build the Teams app package (zip) for the P2P bot. Dev only for now.

Usage: python3 build_package.py dev [out.zip]
Upload in Teams: Apps > Manage your apps > Upload an app > Upload a custom app.
Teams SSO needs webApplicationInfo.id = the Entra app that exposes the API (p2p-agent-<env>, signInAppClientId)
and resource = its Application ID URI api://botid-<bot identity client id> (see infra/p2p/register-bot-app.sh).
"""
import json, os, sys, zipfile
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
APP_IDS = {"dev": "577bbdb3-d1a4-4f65-893f-88789ba127a1"}  # stable Teams app id per environment


def _receipt(d, k, fg, bg):
    """Invoice with text lines and a check badge: procurement + permission-checked. k = scale (1 = 192 px)."""
    d.rounded_rectangle((52*k, 30*k, 132*k, 158*k), 10*k, fill=fg)
    for i, w in enumerate((56, 44, 56, 32)):
        y = (58 + i * 20) * k
        d.rounded_rectangle((68*k, y, (68 + w)*k, y + 8*k), 4*k, fill=bg)
    d.ellipse((104*k, 108*k, 164*k, 168*k), fill=fg, outline=bg, width=6*k)
    d.line([(118*k, 139*k), (130*k, 151*k), (151*k, 126*k)], fill=bg, width=9*k, joint="curve")


def icons(tmp):
    k = 4  # draw large, then downsample for smooth edges
    big = Image.new("RGB", (192*k, 192*k), "#0f5f78")
    _receipt(ImageDraw.Draw(big), k, "white", "#0f5f78")
    big.resize((192, 192), Image.LANCZOS).save(os.path.join(tmp, "color.png"))
    # outline: white on transparent, 32x32
    big = Image.new("RGBA", (192*k, 192*k), (0, 0, 0, 0))
    _receipt(ImageDraw.Draw(big), k, "white", (0, 0, 0, 0))
    big.resize((32, 32), Image.LANCZOS).save(os.path.join(tmp, "outline.png"))


def manifest(env):
    s = json.load(open(os.path.join(HERE, "..", "settings.json")))[env]
    bot, sso = s["botIdentityClientId"], s["signInAppClientId"]
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/teams/v1.19/MicrosoftTeams.schema.json",
        "manifestVersion": "1.19",
        "version": "0.3.0",
        "id": APP_IDS[env],
        "developer": {"name": "Applied AI Center", "websiteUrl": "https://applied-ai-center.com",
                      "privacyUrl": "https://applied-ai-center.com", "termsOfUseUrl": "https://applied-ai-center.com"},
        "name": {"short": "Procurement Q&A (Azure)", "full": f"Corvane Procurement Q&A, Azure ({env})"},
        "description": {"short": "Ask about purchase orders, invoices and contracts you may see.",
                        "full": "Demo agent over fictional procure-to-pay data. It signs in as you, so you only ever see what you are allowed to see."},
        "icons": {"color": "color.png", "outline": "outline.png"},
        "accentColor": "#0F5F78",
        "bots": [{"botId": bot, "scopes": ["personal"], "supportsFiles": False, "isNotificationOnly": False,
                  "commandLists": [{"scopes": ["personal"], "commands": [
                      {"title": "Which invoices are on hold?", "description": "Invoices you can see that are blocked from payment"},
                      {"title": "What is a manager's limit?", "description": "From the purchasing policy"},
                      {"title": "What was my spend in 2026?", "description": "Spend for the cost centers you own"},
                      {"title": "Top vendors this year?", "description": "Top vendors you can see"}]}]}],
        "permissions": ["identity", "messageTeamMembers"],
        "validDomains": ["token.botframework.com"],
        "webApplicationInfo": {"id": sso, "resource": f"api://botid-{bot}"},
    }


def main():
    env = sys.argv[1] if len(sys.argv) > 1 else "dev"
    out = sys.argv[2] if len(sys.argv) > 2 else f"p2p-agent-{env}-teams.zip"
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        icons(tmp)
        m = manifest(env)
        for c in m["bots"][0]["commandLists"][0]["commands"]:  # Teams schema limits
            assert len(c["title"]) <= 32 and len(c["description"]) <= 128, c
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(m, indent=2))
            z.write(os.path.join(tmp, "color.png"), "color.png")
            z.write(os.path.join(tmp, "outline.png"), "outline.png")
    print(out)


if __name__ == "__main__":
    main()
