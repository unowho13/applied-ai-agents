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


def icons(tmp):
    color = Image.new("RGB", (192, 192), "#0f5f78")
    d = ImageDraw.Draw(color)
    d.rounded_rectangle((36, 52, 156, 140), 14, outline="white", width=8)
    d.polygon([(60, 140), (60, 168), (92, 140)], fill="white")
    color.save(os.path.join(tmp, "color.png"))
    outline = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    d = ImageDraw.Draw(outline)
    d.rounded_rectangle((5, 7, 27, 21), 3, outline="white", width=2)
    d.polygon([(9, 21), (9, 26), (14, 21)], fill="white")
    outline.save(os.path.join(tmp, "outline.png"))


def manifest(env):
    s = json.load(open(os.path.join(HERE, "..", "settings.json")))[env]
    bot, sso = s["botIdentityClientId"], s["signInAppClientId"]
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/teams/v1.19/MicrosoftTeams.schema.json",
        "manifestVersion": "1.19",
        "version": "0.1.0",
        "id": APP_IDS[env],
        "developer": {"name": "Applied AI Center", "websiteUrl": "https://applied-ai-center.com",
                      "privacyUrl": "https://applied-ai-center.com", "termsOfUseUrl": "https://applied-ai-center.com"},
        "name": {"short": f"P2P Agent ({env})", "full": f"P2P Internal Azure Agent ({env})"},
        "description": {"short": "Ask about purchase orders, invoices and contracts you may see.",
                        "full": "Demo agent over fictional procure-to-pay data. It signs in as you, so you only ever see what you are allowed to see."},
        "icons": {"color": "color.png", "outline": "outline.png"},
        "accentColor": "#0F5F78",
        "bots": [{"botId": bot, "scopes": ["personal"], "supportsFiles": False, "isNotificationOnly": False}],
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
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps(manifest(env), indent=2))
            z.write(os.path.join(tmp, "color.png"), "color.png")
            z.write(os.path.join(tmp, "outline.png"), "outline.png")
    print(out)


if __name__ == "__main__":
    main()
