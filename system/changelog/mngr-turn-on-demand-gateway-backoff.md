- The Screen spec (section 15) describes the share gateway minting its relay credential for a `connect-info?relay=1` request instead of on a running stack's first tick and at half life.

- New `system/test_screen_relay_contract.py` holds the Screen service's broker and the share gateway to one relay query, and to bounds that let a mint end inside the time the service waits.
