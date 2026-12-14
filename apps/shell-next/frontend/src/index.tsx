import { installBlitzDomCompat } from "./lib/blitzDomCompat";
import "./index.css";
import { enablePopmotion } from "@pathscale/ui/motion";
import { render } from "@solidjs/web";
import { animate } from "popmotion";
import App from "./App";

installBlitzDomCompat();
enablePopmotion(animate);

const root = document.getElementById("root");
if (!root) {
  throw new Error("Root element #root not found — check rsbuild's html.mountId.");
}

render(() => <App />, root);
