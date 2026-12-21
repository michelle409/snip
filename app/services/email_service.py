import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from ..core.config import SMTP_HOST, SMTP_PORT


def render_email_html(heading: str, message: str, button_text: str = None, button_url: str = None) -> str:
    button_html = ""
    if button_text and button_url:
        button_html = f"""
        <tr>
          <td style="padding: 24px 0;">
            <a href="{button_url}"
               style="background-color:#5046e4; color:#ffffff; padding:12px 28px;
                      border-radius:8px; text-decoration:none; font-weight:600;
                      font-family:Arial, sans-serif; font-size:15px; display:inline-block;">
              {button_text}
            </a>
          </td>
        </tr>
        """

    return f"""
    <html>
      <body style="margin:0; padding:0; background-color:#0f1117; font-family:Arial, sans-serif;">
        <table width="100%" cellpadding="0" cellspacing="0" style="padding:40px 0;">
          <tr>
            <td align="center">
              <table width="480" cellpadding="0" cellspacing="0"
                     style="background-color:#1a1d27; border-radius:12px; padding:32px;">
                <tr>
                  <td>
                    <table cellpadding="0" cellspacing="0">
                      <tr>
                        <td style="background-color:#5046e4; color:#ffffff; width:32px; height:32px;
                                   border-radius:8px; text-align:center; font-weight:bold; font-size:16px;">
                          s/
                        </td>
                        <td style="padding-left:10px; color:#ffffff; font-size:18px; font-weight:600;">
                          snip
                        </td>
                      </tr>
                    </table>
                  </td>
                </tr>
                <tr>
                  <td style="padding-top:28px; color:#ffffff; font-size:20px; font-weight:600;">
                    {heading}
                  </td>
                </tr>
                <tr>
                  <td style="padding-top:12px; color:#9ca3af; font-size:14px; line-height:1.6;">
                    {message}
                  </td>
                </tr>
                {button_html}
                <tr>
                  <td style="padding-top:24px; color:#6b7280; font-size:12px;">
                    If you didn't request this, you can safely ignore this email.
                  </td>
                </tr>
              </table>
            </td>
          </tr>
        </table>
      </body>
    </html>
    """


def send_email(to_email: str, subject: str, body: str, html: str = None):
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = "no-reply@snip.to"
    msg["To"] = to_email

    msg.attach(MIMEText(body, "plain"))
    if html:
        msg.attach(MIMEText(html, "html"))

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
        server.send_message(msg)
