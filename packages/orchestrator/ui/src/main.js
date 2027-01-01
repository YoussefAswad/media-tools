import { mount } from "svelte";
import App from "./App.svelte";
import "./app.css";
import { paint } from "./lib/colours.js";

// the server shows times in this zone (web/localtime.py)
const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
if (zone) document.cookie = `tz=${encodeURIComponent(zone)};path=/;max-age=31536000;samesite=lax`;

paint();
mount(App, { target: document.getElementById("app") });
