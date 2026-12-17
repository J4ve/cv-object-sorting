# Photos of real line tracks, used by the Figure-8 tests

Neither photo was taken from the robot, and neither shows the course track. The tests cut
camera-sized views out of them, so the pixels are real but the viewpoint is not.

<table>
  <tr><th>File</th><th>Source</th><th>Author and license</th><th>Change</th></tr>
  <tr><td><code>loop-track.jpg</code></td><td><a href="https://commons.wikimedia.org/wiki/File:Mbot2SeguiLineaPista.jpg">Mbot2SeguiLineaPista.jpg</a></td><td>Mattruffoni, <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a></td><td>Scaled down</td></tr>
  <tr><td><code>pen-track.jpg</code></td><td><a href="https://commons.wikimedia.org/wiki/File:Track_Design_for_line_following_robot.JPG">Track Design for line following robot.JPG</a></td><td>Gsparr86, <a href="https://creativecommons.org/licenses/by-sa/4.0/">CC BY-SA 4.0</a></td><td>Scaled down and cropped</td></tr>
</table>

Both files stay under CC BY-SA 4.0.

## items/ (go-to-item policy tests)

<table>
  <tr><th>File</th><th>Shows</th><th>Source</th></tr>
  <tr><td><code>cup-centered.jpg</code></td><td>A glass mug on a green cutting mat, upright</td><td>The project's own robot camera, as boxed by an earlier detector comparison</td></tr>
  <tr><td><code>mug-and-spray-can.jpg</code></td><td>A glass mug and a spray can, in the camera's own landscape orientation</td><td>The project's own robot camera, as boxed by the comparison</td></tr>
  <tr><td><code>laptop-only.jpg</code></td><td>A laptop on a desk, upright</td><td>The project's own robot camera, as boxed by the comparison</td></tr>
  <tr><td><code>dark-spray-can.jpg</code></td><td>A hand holding a spray can in a dark room, upright. YOLO26n misses the can.</td><td>The project's own robot camera, as boxed by the comparison</td></tr>
</table>

These are the comparison's annotated copies: its own boxes and labels are drawn on them, because the
raw frames stayed on another computer. A detector reading them can differ from one reading the raw
frame (the mug's cup scores 0.84 here against 0.77 on the raw frame).
