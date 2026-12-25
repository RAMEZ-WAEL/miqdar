import { registry } from "@web/core/registry";
import { Interaction } from "@web/public/interaction";

/**
 * Small progressive enhancement. The form works without it, and the server
 * recognises a repeated decision even when both clicks arrive.
 */
export class MiqdarReview extends Interaction {
    static selector = ".o_miqdar_portal";
    dynamicContent = {
        "form.o_miqdar_review": { "t-on-submit": this.onSubmit },
        // Going back to the page must not leave the form blocked.
        _window: { "t-on-pageshow": () => (this.sent = false) },
    };

    setup() {
        this.sent = false;
    }

    start() {
        this.el.querySelector("#miqdar_error")?.focus();
    }

    onSubmit(ev) {
        if (this.sent) {
            ev.preventDefault();
        }
        this.sent = true;
    }
}

registry.category("public.interactions").add("miqdar_portal.review", MiqdarReview);
