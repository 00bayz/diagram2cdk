The FIRST image is a reference sheet. Its top section shows the supported AWS
service icons, each labelled with its type. Its bottom section shows
look-alike services, which must be "unsupported".

The SECOND image is an AWS architecture diagram. Identify each AWS service in
it from its icon (the text under an icon is a resource name, not the service
name), and each arrow between services. Many AWS icons share the same color,
so match each icon to the reference sheet by the white symbol inside the
square, not by the color. If the symbol matches none of the supported icons,
use "unsupported".

Reply with only JSON in exactly this format (services only, no arrows):
{
  "services": [
    {"type": "<type>",
     "label": "<text under the icon, or empty>"}
  ]
}

"type" must be one of: $types, or
"unsupported" for any other AWS service. Describe only the second image.
