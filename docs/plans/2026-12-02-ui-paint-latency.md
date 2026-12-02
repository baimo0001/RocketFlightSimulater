# Reduce desktop paint latency

The v1.2.1 resize benchmark still pauses Tk for about 320 ms. A production-DPI
ablation on Windows reproduces 250 ms design and 500 ms chart pauses. During
these gaps the UI thread consumes CPU, while no Python callback exceeds 4 ms.
Replacing only the notebook background images reduces those gaps to about
70 ms and tab changes to about 25 ms. Disabling background plot rendering does
not remove the remaining resize cost.

Tk tiles the centre of an image element rather than scaling it. The 8 x 8
background with a 3-pixel border has a 2 x 2 centre. Painting nested notebooks
therefore performs thousands of tiny native image copies. Use a larger solid
background with the same two-pixel accent edge and explicit small minimum
dimensions, keeping existing tab sizing and colours.

1. Add a notebook repaint regression relative to Tk's native element, and
   verify it fails with the old image. Cover tab geometry and selection.
2. Change only the tab background construction. Check resize, workspace and
   chart behaviour at production Windows DPI and inspect the visible result.
3. Measure alternating fresh-process v1.2.1 / candidate runs. Correct the
   interaction benchmark to use production DPI awareness and report raw data.
   Investigate remaining costs only when an ablation identifies a useful fix.
4. Run the complete regression suite, numerical matrix and native package
   smoke tests. Publish v1.2.2 for Windows x64, Intel Mac and Apple Silicon Mac;
   keep the already published v1.2.1 release immutable.

The user has authorised implementation, pushing and all three platform
releases without additional approval. Numerical solver behaviour is outside
this UI latency change.
