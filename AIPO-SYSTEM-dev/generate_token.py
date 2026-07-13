import os.path
from google_auth_oauthlib.flow import InstalledAppFlow

# These are the exact scopes your app needs
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents",
]

def main():
    client_secrets_file = "credentials/oauth_client.json"
    token_file = "credentials/token.json"

    if not os.path.exists(client_secrets_file):
        print(f"Error: Could not find {client_secrets_file}")
        return

    print("\n========================================================")
    print("ACTION REQUIRED:")
    print("1. Copy the URL that appears below.")
    print("2. Open an INCOGNITO or PRIVATE browser window.")
    print("3. Paste the URL and log in with the correct account.")
    print("========================================================\n")
    
    flow = InstalledAppFlow.from_client_secrets_file(
        client_secrets_file, SCOPES
    )

    # open_browser=False forces it to print the link instead of opening it.
    # prompt='consent select_account' forces Google to let you pick the account.
    # port=8080 matches the redirect_uri registered in your oauth_client.json
    creds = flow.run_local_server(port=8080, open_browser=False, prompt='consent select_account')

    # Save the credentials for the next run
    with open(token_file, "w") as token:
        token.write(creds.to_json())
    print(f"\n=====================================")
    print(f"SUCCESS! Saved token to {token_file}")
    print(f"=====================================\n")

if __name__ == "__main__":
    main()