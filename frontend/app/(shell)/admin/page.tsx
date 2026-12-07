/* app/(shell)/admin/page.tsx — /admin trơn chuyển thẳng sang trang quản trị mặc định. */

import { redirect } from "next/navigation";

export default function AdminIndexPage() {
  redirect("/admin/analytics");
}
