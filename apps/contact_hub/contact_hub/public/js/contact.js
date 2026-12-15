frappe.ui.form.on("Contact", {
    refresh(frm) {
        if (frm.is_new() || !window.ContactHub) return;
        const allowed = ["System Manager", "Communications Agent", "Communications Manager"];
        if (!frappe.user_roles.some(role => allowed.includes(role))) return;
        frm.add_custom_button(__("Conversations"), () => {
            frappe.route_options = {contact: frm.doc.name};
            frappe.set_route("communications");
        });
        const wrapper = frm.fields_dict.custom_contact_hub?.$wrapper?.[0];
        if (wrapper) {
            frm.contact_hub?.destroy();
            frm.contact_hub = window.ContactHub.mount(wrapper, {contact: frm.doc.name});
        }
    }
});
