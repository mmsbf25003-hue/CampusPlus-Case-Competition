CAMPUS+ 1.1    /    The Last Mile Legends    /    XIM University
Private Food for Thought 2.0 prototype

This file covers running on your own computer. To put the site on the
internet with GitHub and Render, read README.md instead.

WINDOWS
If upgrading, close the previous launcher and browser tab first. Use a new
folder for this version. You will need to sign in again.
1. Right-click the ZIP, select Extract All and open the CampusPlus folder.
2. Double-click START_HERE.bat. Keep its window open while using the site.
3. If Chrome or Edge does not open, go to http://localhost:8765 yourself.
4. Click Swiggy MCP below the orange campus illustration.

The Python connector needs Python 3.10 or newer. No pip install, API key or
OpenAI account is required. Python for Windows is available from
https://www.python.org/downloads/windows/

FOR A RELIABLE DEMO
Click Try sample data, then Search restaurants, View menu and Open Campus+ demo.
Campus Kitchen starts with six of seven spots filled. Its mini bowl shows the
item price before packing. The Campus+ screen adds the proposed packing and
fees. The simulation uses the same price rules and time windows as before.
To demonstrate cancellation, choose Simulation and run the story.
You can also try GreenChillyz, Domino’s or butter chicken in sample search.

Sample mode sends real requests to your own Python process, which plays back
local MCP test data. It makes no requests to Swiggy. Describe it as a local
simulation in the video. Opening CampusPlus.html directly starts a separate
offline demo without the Python connection.

TO TRY SWIGGY FOOD
1. Click Swiggy MCP. If you have already chosen the sample, disconnect first.
2. Choose Connect Swiggy for production, or open Developer settings and
   choose Connect to staging if Swiggy has enabled that environment.
3. Use Swiggy’s own sign-in page for phone verification and consent. Never
   put your OTP, bearer token or login details in the project or send them
   to anyone. The XIM college email code inside the simulator is unrelated.
4. After you return, choose your saved campus pickup point. Only short
   address labels are shown. If unclear, check the label in Swiggy first.
5. Search for a dish or restaurant and choose View menu. Prices are menu
   fields as returned by the tool. Check the actual Swiggy bill for final
   prices and taxes. Signed-in search never switches silently to fixtures.

The exact default redirect URI is http://localhost:8765/oauth/callback
Swiggy controls which callbacks and environments work. Dynamic client
registration cannot guarantee access. If the site refuses the callback or
access, return to the home screen and try sample data. Use only authorised access. Staging data is for testing.
Applications for Swiggy access go to https://mcp.swiggy.com/builders/access/

PRIVACY AND SCOPE
The Python app uses Swiggy Food MCP directly. It does not run the example
agent prompt that would order biryani. It has no model API dependency.
Swiggy’s mcp:tools scope can cover more operations than this app uses.
The app only calls get_addresses, search_restaurants and get_restaurant_menu.
A live or staging catalogue can be browsed, but cannot be used for payments,
booking, group orders, refunds or dispatch. Those features are local simulations.
A local disconnect forgets credentials in the Python process. It does not
revoke your Swiggy login. Close the browser tab and press Ctrl+C in the
launcher window to stop. Do not share real account data in a recording.

OTHER COMPUTERS AND CHECKS
From an extracted folder on macOS or Linux run python3 -B server.py.
On Windows the equivalent command is py -3 -B server.py.
If the default port is busy, close the old launcher or pick --port 8766
for sample use. Changing the port also changes the OAuth callback.
Run offline checks from the CampusPlus folder with
python -B -m unittest discover -s tests -v

If an address error persists, share just the short code shown on screen.
Do not share your OTP, account details or saved addresses.

Swiggy documentation
https://mcp.swiggy.com/builders/docs/build/read-tool-results/
https://mcp.swiggy.com/builders/docs/start/authenticate/
https://mcp.swiggy.com/builders/docs/reference/protocol/
https://mcp.swiggy.com/builders/docs/reference/food/
https://mcp.swiggy.com/builders/docs/operate/access/
