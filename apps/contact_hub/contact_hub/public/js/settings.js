frappe.ui.form.on("CH Settings", {
    refresh(frm) {
        frappe.call('contact_hub.api.sms_providers').then(r => frm.set_df_property('sms_provider','options',r.message));
        frm.add_custom_button(__("Generate webhook secret"), async () => {
            await frappe.call("contact_hub.api.rotate_webhook_secret");
            await frm.reload_doc();
            frappe.msgprint(__("A new signing secret was saved. Enter it in your provider bridge using the Password field."));
        });
        frm.add_custom_button(__("Configure email"), () => {
            if (frm.doc.email_account) return frappe.set_route("Form", "Email Account", frm.doc.email_account);
            frappe.new_doc("Email Account", {email_id:frm.doc.email_address, email_account_name:"Contact Hub Mail",
                enable_incoming:0, enable_outgoing:0, append_to:"Communication"});
        });
        frm.add_custom_button(__("Setup guide"), () => window.open("/assets/contact_hub/setup.html", "_blank"));
    }
});
