/* sledjobs-digest-clock: wakes the morning alert digests at 06:30 Eastern on
 * weekdays (clock.js says why and how; README.md says how to deploy it).
 *
 * It answers no request (wrangler.toml gives it no address) and holds one
 * secret, GITHUB_DISPATCH_TOKEN: a fine-grained GitHub token that may run
 * this repository's workflows and do nothing else. Without it, it logs that
 * it is off and asks nothing. */
import { dispatch, eastern, isSendTime } from "./clock.js";

export default {
  async scheduled(controller, env) {
    const when = controller.scheduledTime;
    if (!isSendTime(when)) {
      const et = eastern(when);
      console.log(`${new Date(when).toISOString()} is ${String(et.hour).padStart(2, "0")}:` +
                  `${String(et.minute).padStart(2, "0")} in New York: not the send hour, nothing asked`);
      return;
    }
    await dispatch(env);
  },
};
