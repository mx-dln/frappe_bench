frappe.ui.form.on("Contact", {
    refresh(frm) {
        if (frm.is_new() || !window.ContactHub) return;
        const allowed = ["System Manager", "Communications Agent", "Communications Manager"];
        if (!frappe.user_roles.some(role => allowed.includes(role))) return;
        const wrapper = frm.fields_dict.custom_contact_hub?.$wrapper?.[0];
        if (wrapper) {
            arrange_contact_workspace(wrapper);
            frm.contact_hub?.destroy();
            frm.contact_hub = window.ContactHub.mount(wrapper, {contact: frm.doc.name});
            frm.add_custom_button(__("Conversations"), () => {
                wrapper.scrollIntoView({behavior: "smooth", block: "start"});
                wrapper.querySelector("textarea")?.focus({preventScroll: true});
            });
        }
    }
});

function arrange_contact_workspace(wrapper) {
    const conversation = wrapper.closest(".form-section");
    const page = wrapper.closest(".form-page");
    if (!conversation || !page) return;
    let workspace = page.querySelector(":scope > .ch-contact-workspace");
    if (!workspace) {
        const sections = Array.from(page.children).filter(node => node.matches(".form-section"));
        workspace = document.createElement("div");
        workspace.className = "ch-contact-workspace";
        const details = document.createElement("div");
        details.className = "ch-contact-details";
        const heading = document.createElement("h4");
        heading.className = "ch-contact-details-title";
        heading.textContent = __("Contact details");
        details.append(heading);
        workspace.append(details);
        page.prepend(workspace);
        for (const section of sections) {
            if (section === conversation) {
                section.classList.add("ch-contact-conversation");
                workspace.append(section);
            } else {
                details.append(section);
            }
        }
    }
}
